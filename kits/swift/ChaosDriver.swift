// ChaosDriver.swift: drop-in driver kit for Swift games (chaos.py SIM mode). No dependencies (Foundation only).
//
// 1. Make your game's rules runnable without a screen (a model / logic layer you can step: update(dt), handle(input)).
//    SpriteKit scenes can also be stepped headless: create the SKScene, then call scene.update(t) yourself.
// 2. Conform one type to ChaosGame and call runChaosDriver(MyGame()) from a macOS command-line target's main.swift
//    that compiles your logic files + this file, e.g.:
//      swiftc -O -o .build/chaos_driver Sources/Logic/*.swift ../_tools/chaos/kits/swift/ChaosDriver.swift chaos/main.swift
// 3. Point the game's chaos.json "driver" at the binary. Run: python3 ../_tools/chaos/chaos.py run chaos.json
//
// A Swift crash (fatalError, force-unwrap of nil, array out of range) kills the process: chaos.py records it as a crash
// with the last inputs, and shrinks it. Thrown errors become {"ok":false} with the error text.
import Foundation

public struct ChaosAction {
    public let name: String; public let weight: Int; public let repeatMin: Int; public let repeatMax: Int
    public init(_ name: String, weight: Int = 1, repeat r: ClosedRange<Int> = 1...20) {
        self.name = name; self.weight = weight; repeatMin = r.lowerBound; repeatMax = r.upperBound
    }
}

public struct ChaosViolation {
    public let rule: String; public let detail: String
    public init(_ rule: String, _ detail: String) { self.rule = rule; self.detail = detail }
}

public struct ChaosStep {
    /// shown in bug reports (keep it small: position, level, hp, mode...)
    public var state: [String: Any] = [:]
    /// what the bot reached, e.g. "level:3", "screen:shop" (counted across runs)
    public var coverage: [String] = []
    /// broken game rules found during this step (hp < 0, inside a wall, stuck in a menu, ...)
    public var violations: [ChaosViolation] = []
    /// end this run early (level finished, game over screen)
    public var done = false
    public init() {}
}

public protocol ChaosGame {
    var name: String { get }
    /// true when the same seed + inputs always give the same result (lets chaos.py shrink and replay bugs)
    var deterministic: Bool { get }
    var scenarios: [String] { get }
    var actions: [ChaosAction] { get }
    /// start a fresh game in `scenario` with RNG `seed`
    mutating func reset(scenario: String, seed: UInt64) throws -> ChaosStep
    /// hold `action` for `repeat` frames/ticks, then check your rules
    mutating func step(action: String, repeat: Int) throws -> ChaosStep
}

private func out(_ obj: [String: Any]) {
    if let d = try? JSONSerialization.data(withJSONObject: obj, options: []), let s = String(data: d, encoding: .utf8) {
        FileHandle.standardOutput.write((s + "\n").data(using: .utf8)!)
    }
}

private func encode(_ s: ChaosStep) -> [String: Any] {
    var o: [String: Any] = ["ok": true, "state": s.state, "coverage": s.coverage, "done": s.done]
    if !s.violations.isEmpty { o["violations"] = s.violations.map { ["rule": $0.rule, "detail": $0.detail] } }
    return o
}

public func runChaosDriver<G: ChaosGame>(_ game: G) {
    var g = game
    setvbuf(stdout, nil, _IONBF, 0)
    while let line = readLine() {
        guard let data = line.data(using: .utf8),
              let msg = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
              let cmd = msg["cmd"] as? String else { continue }
        switch cmd {
        case "hello":
            out(["ok": true, "game": g.name, "deterministic": g.deterministic, "scenarios": g.scenarios,
                 "actions": g.actions.map { ["name": $0.name, "weight": $0.weight, "repeat": [$0.repeatMin, $0.repeatMax]] }])
        case "reset":
            do { out(encode(try g.reset(scenario: msg["scenario"] as? String ?? g.scenarios.first ?? "default",
                                       seed: UInt64((msg["seed"] as? Int) ?? 0)))) }
            catch { out(["ok": false, "error": "\(error)"]) }
        case "step":
            do { out(encode(try g.step(action: msg["action"] as? String ?? "", repeat: (msg["repeat"] as? Int) ?? 1))) }
            catch { out(["ok": false, "error": "\(error)"]) }
        case "quit":
            return
        default:
            out(["ok": false, "error": "unknown cmd \(cmd)"])
        }
    }
}
