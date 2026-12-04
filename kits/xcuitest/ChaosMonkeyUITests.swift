// ChaosMonkeyUITests.swift: random real touches on ANY iOS app (Swift, SpriteKit, Unity...), for chaos.py
// `device --platform ios-ui`. XCUITest is the only way to send real taps/drags to an iOS app (simulator or device).
//
// Setup once per game: add a UI Testing Bundle target to the Xcode project (File > New > Target > UI Testing Bundle),
// add this file to it, and set the game's chaos.json:
//   "device": {"ios_ui": {"project": "ios/MyGame.xcodeproj", "scheme": "MyGame", "test": "MyGameUITests/ChaosMonkeyUITests",
//              "destination": "platform=iOS Simulator,name=iPhone 17 Pro",
//              "regions": [{"name":"stick","rect":[2,55,30,95],"kind":"drag","weight":4}, ...]}}
// chaos.py passes CHAOS_MINUTES / CHAOS_SEED / CHAOS_REGIONS (rects in % of the screen) through TEST_RUNNER_ env vars.
// Every touch prints "CHAOS_EVENT t=<s> <what>"; if the app leaves the foreground (crash) the test fails with the last
// 30 touches, so the crash comes with its inputs.
import XCTest

final class ChaosMonkeyUITests: XCTestCase {
    struct Region: Decodable { let name: String; let rect: [Double]; let kind: String?; let weight: Int? }

    func testChaosMonkey() throws {
        let env = ProcessInfo.processInfo.environment
        let minutes = Double(env["CHAOS_MINUTES"] ?? "3") ?? 3
        var rng = SplitMix(seed: UInt64(env["CHAOS_SEED"] ?? "1") ?? 1)
        let regions: [Region] = (try? JSONDecoder().decode([Region].self, from: Data((env["CHAOS_REGIONS"] ?? "[]").utf8))) ?? []
        let regs = regions.isEmpty ? [Region(name: "screen", rect: [5, 10, 95, 95], kind: "tap", weight: 1)] : regions
        let total = regs.reduce(0) { $0 + ($1.weight ?? 1) }

        let app = XCUIApplication()
        app.launch()
        sleep(5)
        let t0 = Date(); var recent: [String] = []
        while Date().timeIntervalSince(t0) < minutes * 60 {
            var pick = Int(rng.next() % UInt64(total)); var r = regs[0]
            for g in regs { pick -= g.weight ?? 1; if pick < 0 { r = g; break } }
            func pt() -> XCUICoordinate {
                let x = (r.rect[0] + Double(rng.next() % 1000) / 1000 * (r.rect[2] - r.rect[0])) / 100
                let y = (r.rect[1] + Double(rng.next() % 1000) / 1000 * (r.rect[3] - r.rect[1])) / 100
                return app.coordinate(withNormalizedOffset: CGVector(dx: x, dy: y))
            }
            let what: String
            if r.kind == "drag" {
                let a = pt(), b = pt(); let hold = 0.05 + Double(rng.next() % 100) / 100
                a.press(forDuration: hold, thenDragTo: b); what = "drag \(r.name) hold=\(hold)"
            } else if r.kind == "hold" {
                let d = 0.2 + Double(rng.next() % 150) / 100
                pt().press(forDuration: d); what = "hold \(r.name) \(d)s"
            } else {
                pt().tap(); what = "tap \(r.name)"
            }
            let line = String(format: "t=%.2f %@", Date().timeIntervalSince(t0), what)
            print("CHAOS_EVENT " + line); recent.append(line); if recent.count > 30 { recent.removeFirst() }
            if app.state != .runningForeground {
                XCTFail("CHAOS_APP_DIED after:\n" + recent.joined(separator: "\n")); return
            }
        }
        print("CHAOS_MONKEY_DONE")
    }
}

/// Seeded RNG so a run's touch sequence can be repeated with the same CHAOS_SEED.
struct SplitMix { var s: UInt64; init(seed: UInt64) { s = seed }
    mutating func next() -> UInt64 { s &+= 0x9E3779B97F4A7C15; var z = s; z = (z ^ (z >> 30)) &* 0xBF58476D1CE4E5B9; z = (z ^ (z >> 27)) &* 0x94D049BB133111EB; return z ^ (z >> 31) } }
