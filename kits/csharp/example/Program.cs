// Example + self-test game for the C# kit: planted IndexOutOfRange at (13,7) after 3+ jumps.
using System;
using System.Collections.Generic;
using System.Linq;
using Chaos;

sealed class GridGame : IChaosGame
{
    public string Name => "csharp-example"; public bool Deterministic => true;
    public IReadOnlyList<string> Scenarios => new[] { "a" };
    public IReadOnlyList<ChaosAction> Actions => new[] { "l", "r", "u", "d" }.Select(n => new ChaosAction(n, 2, 1, 4)).Append(new ChaosAction("jump", 1, 1, 1)).ToList<ChaosAction>();
    int x, y, jumps; readonly int[] cells = new int[13];
    public ChaosStep Reset(string scenario, long seed) { x = y = jumps = 0; return new ChaosStep { Coverage = { "cell:0,0" } }; }
    public ChaosStep Step(string action, int repeat)
    {
        for (int i = 0; i < repeat; i++)
            switch (action) { case "l": x = Math.Max(0, x - 1); break; case "r": x = Math.Min(19, x + 1); break; case "u": y = Math.Max(0, y - 1); break; case "d": y = Math.Min(19, y + 1); break; default: jumps++; break; }
        if (x == 13 && y == 7 && jumps >= 3) _ = cells[x];   // planted crash
        var s = new ChaosStep { State = { ["x"] = x, ["y"] = y }, Coverage = { $"cell:{x},{y}" } };
        if (x == 19 && y == 19) s.Violations.Add(new ChaosViolation("corner", "stood in the corner"));
        return s;
    }
}

static class Program { static void Main() => ChaosDriver.Run(new GridGame()); }
