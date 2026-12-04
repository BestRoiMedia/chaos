#!/usr/bin/env python3
"""chaos: game-agnostic chaos / soak bug finder (Best ROI Media). AI-facing: one JSON verdict per command on stdout,
exit 0 = PASS/WARN, 1 = FAIL (bugs found), 2 = bad input.

Two modes:
  SIM    (best): a game ships a DRIVER (any executable) that runs its simulation headless and speaks JSON lines on
         stdin/stdout. chaos.py throws thousands of random-but-seeded input sequences at it, collects crashes and
         rule violations, saves an exact REPRO for each distinct bug, then SHRINKS it to the shortest input sequence
         that still fails. Deterministic drivers make every bug replayable forever (`chaos.py replay`).
  DEVICE (any game, no driver): drives the real app on an Android device/emulator over adb (random taps/drags in the
         game's control regions) and/or launches it on the iOS simulator with a launch file (e.g. an in-game bot),
         while the device log is scanned for crash patterns. Finds crashes, ANRs and logged errors; repro = timeline.

COMMANDS
  run CONFIG.json [--runs N] [--steps L] [--seed S] [--minutes M] [--scenario NAME] [--out DIR] [--no-shrink]
  replay REPRO.json [--config CONFIG.json]       re-run one saved bug; exit 1 while it still fails
  device CONFIG.json [--platform android|ios|ios-ui] [--minutes M] [--out DIR]
         android: random taps/drags over adb.  ios: launch on the simulator with a launch file (in-game bot) + log scan.
         ios-ui: real random touches via the XCUITest monkey (kits/xcuitest/ChaosMonkeyUITests.swift) on sim or device.

KITS (kits/): drivers for SIM mode in any language. swift/ChaosDriver.swift, kotlin/ChaosDriver.kt, csharp/ChaosDriver.cs
  (each has example/ = a tiny game with a planted bug that `selftest` compiles and must catch), xcuitest/ (iOS monkey).
  selftest                                       built-in fake driver with a planted bug; must find + shrink it

DRIVER PROTOCOL (one JSON object per line; every reply has "ok"; ok:false + "error" = crash in the game code)
  -> {"cmd":"hello"}                      <- {"ok":true,"game":"x","deterministic":true,"actions":[{"name":"walk_N","weight":3,
                                              "repeat":[4,40]}, ...],"scenarios":["a","b"]}
  -> {"cmd":"reset","scenario":"a","seed":7}   <- {"ok":true,"state":{...},"coverage":["map:a",...]}
  -> {"cmd":"step","action":"walk_N","repeat":12}
                                          <- {"ok":true,"state":{...},"coverage":[new keys],"violations":[{"rule":"in_wall",
                                              "detail":"..."}],"done":false}
  -> {"cmd":"quit"}
  "repeat" = how many sim ticks/frames the action is held (the driver decides what a tap means).
  "state" is opaque (shown in reports). "coverage" keys are counted (what the bot reached). "done" ends a run early.

CONFIG.json (in the game folder)
  {"game": "borough", "driver": ["tools/chaos_driver.sh"], "cwd": ".",
   "runs": 200, "steps": 400, "step_timeout_s": 10, "scenarios": null,      (null = all the driver offers)
   "weights": {"walk_N": 3},                                                 (override driver weights)
   "out": "Builds/chaos",
   "device": {"android": {"package": "com.x", "adb": "path/to/adb", "adb_port": 5037, "serial": "...",
                          "regions": [{"name":"stick","rect":[2,55,30,95],"kind":"drag","weight":4},
                                      {"name":"attack","rect":[78,70,96,96],"kind":"tap","weight":3}],
                          "launch_file": {"device_path": "/sdcard/Android/data/com.x/files/x_launch.json", "json": {...}}},
              "ios": {"bundle": "com.x", "simulator": "My Sim Name", "app": "Builds/*-iphonesimulator/*.app",
                      "launch_file": {"name": "x_launch.json", "json": {...}}},
              "crash_patterns": ["FATAL EXCEPTION", "Exception", "MY_GAME_ERROR"], "ok_patterns": ["BOT DONE"]}}
"""
import argparse, json, os, random, re, subprocess, sys, threading, time, hashlib, queue

HERE = os.path.dirname(os.path.abspath(__file__))


def emit(result, problems=(), next_actions=(), outputs=None, metrics=None, code=None):
    print(json.dumps({"tool": "chaos", "result": result, "problems": list(problems), "next_actions": list(next_actions),
                      "outputs": outputs or {}, "metrics": metrics or {}}, indent=1))
    sys.exit(code if code is not None else (1 if result == "FAIL" else 0))


# ------------------------------------------------------------------ driver process
class DriverError(Exception):
    pass


class Driver:
    def __init__(self, cmd, cwd, timeout):
        self.cmd, self.cwd, self.timeout = cmd, cwd, timeout
        self.p = None
        self.start()

    def start(self):
        self.close()
        self.p = subprocess.Popen(self.cmd, cwd=self.cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, bufsize=1)
        self.q = queue.Queue()
        self.err = []
        threading.Thread(target=self._pump, args=(self.p.stdout, self.q), daemon=True).start()
        threading.Thread(target=self._pump_err, daemon=True).start()

    @staticmethod
    def _pump(stream, q):
        for line in stream:
            q.put(line)
        q.put(None)

    def _pump_err(self):
        for line in self.p.stderr:
            self.err.append(line)
            del self.err[:-40]

    def ensure(self):
        """Restart the driver after a crash (Swift traps and native crashes kill the process) and say hello again."""
        if self.p is None or self.p.poll() is not None:
            self.start()
            self.call({"cmd": "hello"}, timeout=300)

    def call(self, obj, timeout=None):
        if self.p.poll() is not None:
            raise DriverError(f"driver exited (code {self.p.returncode}): {''.join(self.err)[-600:]}")
        try:
            self.p.stdin.write(json.dumps(obj) + "\n"); self.p.stdin.flush()
        except BrokenPipeError:
            raise DriverError(f"driver died: {''.join(self.err)[-600:]}")
        t_end = time.time() + (timeout or self.timeout)
        while True:
            try:
                line = self.q.get(timeout=max(0.01, t_end - time.time()))
            except queue.Empty:
                self.start()
                raise DriverError(f"TIMEOUT: no reply to {obj.get('cmd')} within {timeout or self.timeout}s (hang / infinite loop?)")
            if line is None:
                raise DriverError(f"driver exited mid-reply: {''.join(self.err)[-600:]}")
            line = line.strip()
            if not line.startswith("{"):
                continue  # driver chatter on stdout is ignored
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                continue

    def close(self):
        if self.p and self.p.poll() is None:
            try:
                self.p.stdin.write('{"cmd":"quit"}\n'); self.p.stdin.flush(); self.p.wait(2)
            except Exception:
                self.p.kill()


def load_config(path):
    cfg = json.load(open(path))
    base = os.path.dirname(os.path.abspath(path))
    cfg["_base"] = base
    cfg["_cwd"] = os.path.normpath(os.path.join(base, cfg.get("cwd", ".")))
    return cfg


def make_driver(cfg):
    cmd = cfg["driver"] if isinstance(cfg["driver"], list) else [cfg["driver"]]
    d = Driver(cmd, cfg["_cwd"], cfg.get("step_timeout_s", 10))
    h = d.call({"cmd": "hello"}, timeout=cfg.get("hello_timeout_s", 300))
    if not h.get("ok"):
        raise DriverError("hello failed: " + json.dumps(h)[:400])
    return d, h


# ------------------------------------------------------------------ one run
def sig_of(kind, rule, detail):
    """Distinct-bug signature: kind + rule + detail with numbers blurred (positions/ticks differ per run)."""
    d = re.sub(r"-?\d+(\.\d+)?", "#", str(detail))[:160]
    return f"{kind}:{rule}:{d}"


def play(d, scenario, seed, steps_or_plan, actions, weights, rng_seed=None):
    """steps_or_plan: int (random) or list of [action, repeat]. Returns dict(plan, failure, coverage, steps, state)."""
    d.ensure()
    try:
        r = d.call({"cmd": "reset", "scenario": scenario, "seed": seed})
    except DriverError as e:
        return {"plan": [], "failure": {"kind": "crash", "rule": "reset", "detail": str(e)[:500], "at": 0}, "coverage": set(), "steps": 0}
    if not r.get("ok"):
        return {"plan": [], "failure": {"kind": "crash", "rule": "reset", "detail": r.get("error", "?"), "at": 0,
                                        "trace": r.get("trace")}, "coverage": set(), "steps": 0}
    cov = set(r.get("coverage", []))
    rnd = random.Random(rng_seed if rng_seed is not None else seed)
    plan = steps_or_plan if isinstance(steps_or_plan, list) else None
    n = len(plan) if plan is not None else steps_or_plan
    names = [a["name"] for a in actions]
    w = [weights.get(a["name"], a.get("weight", 1)) for a in actions]
    rep = {a["name"]: a.get("repeat", [1, 20]) for a in actions}
    done_plan, state = [], r.get("state")
    for i in range(n):
        if plan is not None:
            act, k = plan[i]
        else:
            act = rnd.choices(names, w)[0]
            lo, hi = rep[act]
            k = rnd.randint(lo, hi)
        done_plan.append([act, k])
        try:
            r = d.call({"cmd": "step", "action": act, "repeat": k})
        except DriverError as e:
            kind = "hang" if str(e).startswith("TIMEOUT") else "crash"
            # process death (native crash) = same bug class as an exception reply; detail = last stderr lines
            return {"plan": done_plan, "failure": {"kind": "crash" if kind == "crash" else "hang", "rule": "exception" if kind == "crash" else "hang",
                                                   "detail": str(e)[:500], "at": i},
                    "coverage": cov, "steps": i + 1, "state": state}
        if not r.get("ok"):
            return {"plan": done_plan, "failure": {"kind": "crash", "rule": "exception", "detail": r.get("error", "?")[:500],
                                                   "trace": r.get("trace"), "at": i}, "coverage": cov, "steps": i + 1, "state": state}
        cov.update(r.get("coverage", []))
        state = r.get("state", state)
        if r.get("violations"):
            v = r["violations"][0]
            return {"plan": done_plan, "failure": {"kind": "violation", "rule": v.get("rule", "?"), "detail": v.get("detail", ""),
                                                   "at": i, "all": r["violations"][:5]}, "coverage": cov, "steps": i + 1, "state": state}
        if r.get("done"):
            break
    return {"plan": done_plan, "failure": None, "coverage": cov, "steps": len(done_plan), "state": state}


def still_fails(d, scenario, seed, plan, want):
    res = play(d, scenario, seed, plan, [], {})
    f = res["failure"]
    return f is not None and f["kind"] == want["kind"] and f["rule"] == want["rule"]


def shrink(d, scenario, seed, plan, want, budget_s=120):
    """ddmin over input chunks, then shorten each held repeat. Needs a deterministic driver."""
    t0 = time.time()
    plan = [list(x) for x in plan[: want["at"] + 1]]
    n = 2
    while len(plan) >= 2 and time.time() - t0 < budget_s:
        chunk = max(1, len(plan) // n); reduced = False
        for i in range(0, len(plan), chunk):
            cand = plan[:i] + plan[i + chunk:]
            if cand and still_fails(d, scenario, seed, cand, want):
                plan, n, reduced = cand, max(2, n - 1), True
                break
        if not reduced:
            if chunk == 1:
                break
            n = min(len(plan), n * 2)
    for i in range(len(plan)):
        if time.time() - t0 > budget_s:
            break
        while plan[i][1] > 1:
            cand = [list(x) for x in plan]; cand[i][1] = max(1, plan[i][1] // 2)
            if still_fails(d, scenario, seed, cand, want):
                plan = cand
            else:
                break
    return plan


# ------------------------------------------------------------------ commands
def cmd_run(a):
    cfg = load_config(a.config)
    out = os.path.join(cfg["_cwd"], a.out or cfg.get("out", "chaos_out")); os.makedirs(out, exist_ok=True)
    t_start = time.time()
    try:
        d, hello = make_driver(cfg)
    except DriverError as e:
        emit("FAIL", [{"level": "FAIL", "check": "DRIVER", "detail": str(e)[:600], "hint": "fix the driver so `hello` answers"}])
    actions = hello["actions"]; weights = cfg.get("weights", {})
    scen = [a.scenario] if a.scenario else (cfg.get("scenarios") or hello.get("scenarios") or ["default"])
    runs = a.runs or cfg.get("runs", 100); steps = a.steps or cfg.get("steps", 300)
    base_seed = a.seed if a.seed is not None else int(time.time()) % 100000
    bugs, coverage, total_steps, n_runs = {}, {}, 0, 0
    for i in range(runs):
        if a.minutes and time.time() - t_start > a.minutes * 60:
            break
        sc = scen[i % len(scen)]; seed = base_seed + i
        res = play(d, sc, seed, steps, actions, weights)
        n_runs += 1; total_steps += res["steps"]
        for k in res["coverage"]:
            coverage[k] = coverage.get(k, 0) + 1
        f = res["failure"]
        if not f:
            continue
        s = sig_of(f["kind"], f["rule"], f["detail"])
        if s in bugs:
            bugs[s]["hits"] += 1
            continue
        plan = res["plan"]
        if hello.get("deterministic") and not a.no_shrink:
            plan = shrink(d, sc, seed, plan, f, budget_s=cfg.get("shrink_budget_s", 120))
        rid = hashlib.sha1(s.encode()).hexdigest()[:8]
        repro = {"game": hello.get("game"), "scenario": sc, "seed": seed, "plan": plan, "failure": f,
                 "state_at_failure": res.get("state"), "original_steps": res["steps"], "signature": s}
        rp = os.path.join(out, f"repro_{rid}.json"); json.dump(repro, open(rp, "w"), indent=1)
        bugs[s] = {"id": rid, "kind": f["kind"], "rule": f["rule"], "detail": str(f["detail"])[:300], "scenario": sc,
                   "seed": seed, "steps_to_fail": len(plan), "repro": os.path.relpath(rp, cfg["_cwd"]), "hits": 1,
                   "trace": (f.get("trace") or "")[:800]}
    d.close()
    cov_by_kind = {}
    for k in coverage:
        cov_by_kind.setdefault(k.split(":")[0], []).append(k)
    report = {"game": hello.get("game"), "runs": n_runs, "steps": total_steps, "seed": base_seed, "seconds": round(time.time() - t_start, 1),
              "bugs": list(bugs.values()), "coverage": {k: sorted(v) for k, v in cov_by_kind.items()}}
    json.dump(report, open(os.path.join(out, "report.json"), "w"), indent=1)
    probs = [{"level": "FAIL", "check": b["kind"].upper(), "detail": f"{b['rule']}: {b['detail'][:200]}", "where": b["scenario"],
              "hint": f"python3 {os.path.relpath(__file__)} replay {b['repro']} --config {a.config}  ({b['steps_to_fail']} steps, hit {b['hits']}x)"}
             for b in bugs.values()]
    emit("FAIL" if bugs else "PASS", probs,
         ["fix each bug, then replay its repro until it passes, then turn it into a permanent test"] if bugs else
         ["raise --runs/--steps or add scenarios to widen coverage"],
         {"report": os.path.join(out, "report.json")},
         {"runs": n_runs, "steps": total_steps, "bugs": len(bugs), "coverage": {k: len(v) for k, v in cov_by_kind.items()},
          "seconds": report["seconds"], "seed": base_seed})


def cmd_replay(a):
    rp = json.load(open(a.repro))
    cfg = load_config(a.config) if a.config else None
    if cfg is None:
        emit("FAIL", [{"level": "FAIL", "check": "ARGS", "detail": "--config needed", "hint": "pass the game's chaos config"}], code=2)
    d, hello = make_driver(cfg)
    res = play(d, rp["scenario"], rp["seed"], rp["plan"], [], {})
    d.close()
    f = res["failure"]
    same = f is not None and f["kind"] == rp["failure"]["kind"] and f["rule"] == rp["failure"]["rule"]
    emit("FAIL" if same else "PASS",
         [{"level": "FAIL", "check": f["kind"].upper(), "detail": f"{f['rule']}: {str(f['detail'])[:300]}", "hint": "still reproduces"}] if same else [],
         [] if same else ["bug no longer reproduces: keep the repro as a regression test"],
         {}, {"steps": res["steps"], "state": res.get("state"), "failure": f})


# ------------------------------------------------------------------ device mode
def cmd_device(a):
    cfg = load_config(a.config)
    dev = cfg.get("device") or {}
    out = os.path.join(cfg["_cwd"], a.out or cfg.get("out", "chaos_out"), "device"); os.makedirs(out, exist_ok=True)
    pats = [re.compile(p) for p in dev.get("crash_patterns", ["FATAL EXCEPTION", "Exception"])]
    okp = [re.compile(p) for p in dev.get("ok_patterns", [])]
    minutes = a.minutes or dev.get("minutes", 3)
    plat = a.platform or ("android" if "android" in dev else "ios")
    hits, oks, timeline = [], [], []
    rnd = random.Random(a.seed or 1)
    if plat == "ios-ui":
        ui = dev["ios_ui"]; env = dict(os.environ)
        env["TEST_RUNNER_CHAOS_MINUTES"] = str(minutes); env["TEST_RUNNER_CHAOS_SEED"] = str(a.seed or 1)
        env["TEST_RUNNER_CHAOS_REGIONS"] = json.dumps(ui.get("regions", []))
        logp = os.path.join(out, "xcuitest.txt")
        cmd = ["xcodebuild", "test", "-project", os.path.join(cfg["_cwd"], ui["project"]), "-scheme", ui["scheme"],
               "-destination", ui.get("destination", "platform=iOS Simulator,name=iPhone 17 Pro"), "-only-testing:" + ui["test"]]
        with open(logp, "w") as lf:
            rc = subprocess.run(cmd, stdout=lf, stderr=subprocess.STDOUT, env=env, timeout=minutes * 60 + 900).returncode
        text = open(logp, errors="ignore").read()
        timeline = [l.split("CHAOS_EVENT ", 1)[1] for l in text.splitlines() if "CHAOS_EVENT " in l][-60:]
        if "CHAOS_APP_DIED" in text:
            hits.append({"pattern": "APP_DIED", "line": text[text.index("CHAOS_APP_DIED"):][:600]})
        elif rc != 0 and "CHAOS_MONKEY_DONE" not in text:
            hits.append({"pattern": "XCUITEST_FAILED", "line": "xcodebuild test exit %d (see %s)" % (rc, logp)})
        for line in text.splitlines():
            if any(p.search(line) for p in pats) and "CHAOS_EVENT" not in line:
                hits.append({"pattern": next(p.pattern for p in pats if p.search(line)), "line": line.strip()[:300]})
            if any(p.search(line) for p in okp):
                oks.append(line.strip()[:200])
    elif plat == "android":
        ad = dev["android"]; env = dict(os.environ)
        if ad.get("adb_port"):
            env["ANDROID_ADB_SERVER_PORT"] = str(ad["adb_port"])
            env["ADB_SERVER_SOCKET"] = "tcp:localhost:" + str(ad["adb_port"])
        adb = [ad.get("adb", "adb")] + (["-s", ad["serial"]] if ad.get("serial") else [])
        sh = lambda *c, **k: subprocess.run(adb + list(c), capture_output=True, text=True, env=env, **k)
        if ad.get("launch_file"):
            lf = os.path.join(out, "launch.json"); json.dump(ad["launch_file"]["json"], open(lf, "w"))
            sh("push", lf, ad["launch_file"]["device_path"])
        sh("logcat", "-c")
        logf = open(os.path.join(out, "logcat.txt"), "w")
        lp = subprocess.Popen(adb + ["logcat", "-v", "time"], stdout=logf, stderr=subprocess.STDOUT, env=env)
        sh("shell", "monkey", "-p", ad["package"], "-c", "android.intent.category.LAUNCHER", "1")
        time.sleep(ad.get("boot_wait_s", 8))
        size = sh("shell", "wm", "size").stdout
        m = re.findall(r"(\d+)x(\d+)", size); W, H = map(int, m[-1]) if m else (1080, 2400)
        W, H = max(W, H), min(W, H)  # games run landscape
        regs = ad.get("regions", [{"name": "screen", "rect": [5, 10, 95, 95], "kind": "tap", "weight": 1}])
        t0 = time.time()
        while time.time() - t0 < minutes * 60:
            rg = rnd.choices(regs, [r.get("weight", 1) for r in regs])[0]
            x0, y0, x1, y1 = rg["rect"]
            px = lambda: (int(W * rnd.uniform(x0, x1) / 100), int(H * rnd.uniform(y0, y1) / 100))
            if rg.get("kind") == "drag":
                (ax, ay), (bx, by) = px(), px(); ms = rnd.randint(200, 1500)
                sh("shell", "input", "swipe", str(ax), str(ay), str(bx), str(by), str(ms)); ev = f"drag {rg['name']} {ax},{ay}->{bx},{by} {ms}ms"
            else:
                x, y = px(); sh("shell", "input", "tap", str(x), str(y)); ev = f"tap {rg['name']} {x},{y}"
            timeline.append([round(time.time() - t0, 2), ev]); del timeline[:-200]
            from android_transport import app_health
            health,attempts = app_health(sh,ad['package'])
            if health == 'transport_error':
                hits.append({'pattern':'ADB_TRANSPORT_UNAVAILABLE','line':'device transport unavailable after bounded recovery','t':round(time.time()-t0,1)});break
            if health == 'missing':
                hits.append({"pattern": "APP_DIED", "line": "process gone", "t": round(time.time() - t0, 1)}); break
            if attempts>1 or lp.poll() is not None:
                timeline.append([round(time.time()-t0,2),'ADB transport recovered; app process confirmed alive'])
                if lp.poll() is None:lp.terminate();lp.wait(timeout=5)
                recovered=sh('logcat','-d','-v','time')
                if recovered.returncode==0:logf.write(recovered.stdout);logf.flush()
                lp=subprocess.Popen(adb+['logcat','-v','time','-T','1'],stdout=logf,stderr=subprocess.STDOUT,env=env)
        lp.terminate(); logf.close()
        for line in open(os.path.join(out, "logcat.txt"), errors="ignore"):
            if any(p.search(line) for p in pats):
                hits.append({"pattern": next(p.pattern for p in pats if p.search(line)), "line": line.strip()[:300]})
            if any(p.search(line) for p in okp):
                oks.append(line.strip()[:200])
    else:
        io = dev["ios"]
        lst = subprocess.run(["xcrun", "simctl", "list", "devices", "available"], capture_output=True, text=True).stdout
        mm = re.search(re.escape(io["simulator"]) + r" \(([0-9A-F-]{36})\)", lst)
        if not mm:
            emit("FAIL", [{"level": "FAIL", "check": "DEVICE", "detail": f"no simulator named {io['simulator']}", "hint": "create it"}], code=2)
        U = mm.group(1)
        subprocess.run(["xcrun", "simctl", "boot", U], capture_output=True)
        subprocess.run(["xcrun", "simctl", "bootstatus", U, "-b"], capture_output=True)
        if io.get("app"):   # install the freshest build first (a glob relative to the game folder), else the old app runs
            import glob as _g
            apps = sorted(_g.glob(os.path.join(cfg["_cwd"], io["app"])), key=os.path.getmtime)
            if apps:
                subprocess.run(["xcrun", "simctl", "install", U, apps[-1]], capture_output=True)
        cont = subprocess.run(["xcrun", "simctl", "get_app_container", U, io["bundle"], "data"], capture_output=True, text=True).stdout.strip()
        if io.get("launch_file") and cont:
            json.dump(io["launch_file"]["json"], open(os.path.join(cont, "Documents", io["launch_file"]["name"]), "w"))
        logf = open(os.path.join(out, "simlog.txt"), "w")
        subprocess.run(["xcrun", "simctl", "terminate", U, io["bundle"]], capture_output=True)
        lp = subprocess.Popen(["xcrun", "simctl", "launch", "--console-pty", U, io["bundle"]], stdout=logf, stderr=subprocess.STDOUT)
        t0 = time.time()
        while time.time() - t0 < minutes * 60 and lp.poll() is None:
            time.sleep(2)
        died = lp.poll() is not None and time.time() - t0 < minutes * 60
        lp.terminate(); subprocess.run(["xcrun", "simctl", "terminate", U, io["bundle"]], capture_output=True); logf.close()
        if io.get("launch_file") and cont:
            try: os.remove(os.path.join(cont, "Documents", io["launch_file"]["name"]))
            except OSError: pass
        if died:
            hits.append({"pattern": "APP_DIED", "line": "app exited early", "t": round(time.time() - t0, 1)})
        for line in open(os.path.join(out, "simlog.txt"), errors="ignore"):
            if any(p.search(line) for p in pats):
                hits.append({"pattern": next(p.pattern for p in pats if p.search(line)), "line": line.strip()[:300]})
            if any(p.search(line) for p in okp):
                oks.append(line.strip()[:200])
    uniq = {}
    for h in hits:
        uniq.setdefault(re.sub(r"\d+", "#", h["line"])[:150], h)
    json.dump({"platform": plat, "minutes": minutes, "bugs": list(uniq.values()), "ok": oks[:20], "timeline_tail": timeline[-60:]},
              open(os.path.join(out, "report.json"), "w"), indent=1)
    need_ok = bool(okp) and not oks
    emit("FAIL" if uniq or need_ok else "PASS",
         [{"level": "FAIL", "check": h["pattern"], "detail": h["line"], "hint": "see device/report.json timeline"} for h in uniq.values()]
         + ([{"level": "FAIL", "check": "NO_OK", "detail": "none of ok_patterns appeared", "hint": "the in-game bot did not finish"}] if need_ok else []),
         [], {"report": os.path.join(out, "report.json")}, {"platform": plat, "bugs": len(uniq), "ok_lines": len(oks)})


# ------------------------------------------------------------------ selftest
FAKE = r'''
import json,sys
# fake game: x/y on a 20x20 grid; planted bug: standing on (13,7) with 3+ "jump"s since reset -> exception
x=y=0; j=0
for line in sys.stdin:
    m=json.loads(line); c=m["cmd"]
    if c=="hello": print(json.dumps({"ok":True,"game":"fake","deterministic":True,"scenarios":["a"],
        "actions":[{"name":n,"weight":2,"repeat":[1,4]} for n in ("l","r","u","d")]+[{"name":"jump","weight":1,"repeat":[1,1]}]}))
    elif c=="reset": x=y=0; j=0; print(json.dumps({"ok":True,"state":{"x":0,"y":0},"coverage":["cell:0,0"]}))
    elif c=="step":
        a=m["action"]; k=m["repeat"]
        for _ in range(k):
            if a=="l": x=max(0,x-1)
            if a=="r": x=min(19,x+1)
            if a=="u": y=max(0,y-1)
            if a=="d": y=min(19,y+1)
            if a=="jump": j+=1
        if x==13 and y==7 and j>=3: print(json.dumps({"ok":False,"error":"IndexOutOfRange at (13,7)"}))
        elif x==19 and y==19: print(json.dumps({"ok":True,"state":{"x":x,"y":y},"coverage":["cell:%d,%d"%(x,y)],"violations":[{"rule":"corner","detail":"stood in the corner"}]}))
        else: print(json.dumps({"ok":True,"state":{"x":x,"y":y},"coverage":["cell:%d,%d"%(x,y)]}))
    elif c=="quit": break
    sys.stdout.flush()
'''


def cmd_selftest(a):
    import tempfile
    t = tempfile.mkdtemp(prefix="chaos_self_")
    open(os.path.join(t, "fake.py"), "w").write(FAKE)
    json.dump({"game": "fake", "driver": [sys.executable, "fake.py"], "runs": 300, "steps": 80, "out": "out"}, open(os.path.join(t, "c.json"), "w"))
    r = subprocess.run([sys.executable, __file__, "run", os.path.join(t, "c.json"), "--seed", "1"], capture_output=True, text=True)
    v = json.loads(r.stdout)
    rep = json.load(open(os.path.join(t, "out", "report.json")))
    kinds = {b["rule"] for b in rep["bugs"]}
    ok = "exception" in kinds and "corner" in kinds and all(b["steps_to_fail"] <= 16 for b in rep["bugs"])
    rr = None
    if ok:
        b = next(b for b in rep["bugs"] if b["rule"] == "exception")
        rr = subprocess.run([sys.executable, __file__, "replay", os.path.join(t, b["repro"]), "--config", os.path.join(t, "c.json")], capture_output=True, text=True)
        ok = rr.returncode == 1
    results = {"python": [(b["rule"], b["steps_to_fail"]) for b in rep["bugs"]]}
    probs = [] if ok else [{"level": "FAIL", "check": "SELFTEST", "detail": json.dumps(rep["bugs"])[:600], "hint": "chaos.py is broken"}]
    kits = os.path.join(HERE, "kits")
    import glob as _g
    from shutil import which as _w
    dotnet = os.environ.get("DOTNET") or _w("dotnet") or next(iter(sorted(_g.glob(
        "/Applications/Unity/Hub/Editor/*/Unity.app/Contents/Resources/Scripting/DotNetSdk/dotnet"))), "dotnet")
    kt = os.environ.get("KOTLINC", "/Applications/Android Studio.app/Contents/plugins/Kotlin/kotlinc/bin/kotlinc")
    builds = {
        "swift": (["swiftc", "-O", "-o", os.path.join(t, "swift_driver"), os.path.join(kits, "swift", "ChaosDriver.swift"),
                   os.path.join(kits, "swift", "example", "main.swift")], [os.path.join(t, "swift_driver")], "swiftc"),
        "kotlin": ([kt, os.path.join(kits, "kotlin", "ChaosDriver.kt"), os.path.join(kits, "kotlin", "example", "Main.kt"),
                    "-include-runtime", "-d", os.path.join(t, "kt.jar")], ["java", "-jar", os.path.join(t, "kt.jar")], kt),
        "csharp": ([dotnet, "build", os.path.join(kits, "csharp", "example"), "-o", os.path.join(t, "cs"), "-nologo", "-v", "q"],
                   [dotnet, os.path.join(t, "cs", "ChaosExample.dll")], dotnet),
    }
    for lang, (build, run, tool) in builds.items():
        from shutil import which
        if not (os.path.exists(tool) or which(tool)):
            probs.append({"level": "WARN", "check": "SELFTEST_" + lang.upper(), "detail": f"{tool} not found, kit not tested", "hint": "install it"}); continue
        b = subprocess.run(build, capture_output=True, text=True)
        if b.returncode != 0:
            probs.append({"level": "FAIL", "check": "SELFTEST_" + lang.upper(), "detail": (b.stderr or b.stdout)[-500:], "hint": "the kit does not compile"}); continue
        cj = os.path.join(t, f"c_{lang}.json")
        json.dump({"game": lang, "driver": run, "runs": 300, "steps": 80, "out": "out_" + lang, "hello_timeout_s": 120}, open(cj, "w"))
        subprocess.run([sys.executable, __file__, "run", cj, "--seed", "1"], capture_output=True, text=True)
        rj = json.load(open(os.path.join(t, "out_" + lang, "report.json")))
        rules = {x["rule"] for x in rj["bugs"]}; results[lang] = [(x["rule"], x["steps_to_fail"]) for x in rj["bugs"]]
        crash_rules = {"exception", "crash"}
        if not (rules & crash_rules and "corner" in rules):
            probs.append({"level": "FAIL", "check": "SELFTEST_" + lang.upper(), "detail": json.dumps(rj["bugs"])[:400], "hint": "kit did not report the planted bugs"})
    bad = any(p["level"] == "FAIL" for p in probs)
    emit("FAIL" if bad else ("WARN" if probs else "PASS"), probs, [], {"dir": t}, {"bugs": results, "runs": rep["runs"]})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    s = sp.add_parser("run"); s.add_argument("config"); s.add_argument("--runs", type=int); s.add_argument("--steps", type=int)
    s.add_argument("--seed", type=int); s.add_argument("--minutes", type=float); s.add_argument("--scenario"); s.add_argument("--out")
    s.add_argument("--no-shrink", action="store_true"); s.set_defaults(fn=cmd_run)
    s = sp.add_parser("replay"); s.add_argument("repro"); s.add_argument("--config"); s.set_defaults(fn=cmd_replay)
    s = sp.add_parser("device"); s.add_argument("config"); s.add_argument("--platform", choices=["android", "ios", "ios-ui"])
    s.add_argument("--minutes", type=float); s.add_argument("--out"); s.add_argument("--seed", type=int); s.set_defaults(fn=cmd_device)
    s = sp.add_parser("selftest"); s.set_defaults(fn=cmd_selftest)
    a = ap.parse_args(); a.fn(a)


if __name__ == "__main__":
    main()
