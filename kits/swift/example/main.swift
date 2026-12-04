// Example + self-test game for the Swift kit: a tiny grid game with a planted bug (index out of range when the
// player reaches (13,7) after 3+ jumps). chaos.py selftest compiles this and must find and shrink the crash.
struct GridGame: ChaosGame {
    let name = "swift-example"; let deterministic = true; let scenarios = ["a"]
    let actions = [ChaosAction("l", weight: 2, repeat: 1...4), ChaosAction("r", weight: 2, repeat: 1...4),
                   ChaosAction("u", weight: 2, repeat: 1...4), ChaosAction("d", weight: 2, repeat: 1...4),
                   ChaosAction("jump", weight: 1, repeat: 1...1)]
    var x = 0, y = 0, jumps = 0
    let cells = [Int](repeating: 0, count: 13)

    mutating func reset(scenario: String, seed: UInt64) throws -> ChaosStep {
        x = 0; y = 0; jumps = 0
        var s = ChaosStep(); s.state = ["x": x, "y": y]; s.coverage = ["cell:0,0"]; return s
    }

    mutating func step(action: String, repeat n: Int) throws -> ChaosStep {
        for _ in 0..<n {
            switch action {
            case "l": x = max(0, x - 1)
            case "r": x = min(19, x + 1)
            case "u": y = max(0, y - 1)
            case "d": y = min(19, y + 1)
            default: jumps += 1
            }
        }
        if x == 13 && y == 7 && jumps >= 3 { _ = cells[x] }   // planted crash: index 13 of 13
        var s = ChaosStep(); s.state = ["x": x, "y": y]; s.coverage = ["cell:\(x),\(y)"]
        if x == 19 && y == 19 { s.violations = [ChaosViolation("corner", "stood in the corner")] }
        return s
    }
}

runChaosDriver(GridGame())
