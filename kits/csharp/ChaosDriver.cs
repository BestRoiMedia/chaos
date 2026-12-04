// ChaosDriver.cs: drop-in driver kit for C# / Unity games (chaos.py SIM mode). .NET 6+ console app, System.Text.Json only.
//
// Unity games: keep the rules in plain C# (no UnityEngine) like Borough.Core, compile those files into a small
// `dotnet` console project together with this file, implement IChaosGame, and call ChaosDriver.Run(new MyGame()).
// chaos.json: "driver": ["dotnet", "path/to/Driver.dll"]. Exceptions become {"ok":false} with the stack trace.
using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace Chaos
{
    public sealed record ChaosAction(string Name, int Weight = 1, int RepeatMin = 1, int RepeatMax = 20);
    public sealed record ChaosViolation(string Rule, string Detail);
    public sealed class ChaosStep
    {
        public Dictionary<string, object> State = new();        // shown in bug reports
        public List<string> Coverage = new();                    // what the bot reached ("map:x", "room:x:3")
        public List<ChaosViolation> Violations = new();          // broken rules
        public bool Done;                                        // end the run early
    }
    public interface IChaosGame
    {
        string Name { get; }
        bool Deterministic { get; }
        IReadOnlyList<string> Scenarios { get; }
        IReadOnlyList<ChaosAction> Actions { get; }
        ChaosStep Reset(string scenario, long seed);
        ChaosStep Step(string action, int repeat);
    }

    public static class ChaosDriver
    {
        static string Encode(ChaosStep s)
        {
            var o = new JsonObject { ["ok"] = true, ["state"] = JsonSerializer.SerializeToNode(s.State), ["done"] = s.Done,
                ["coverage"] = new JsonArray(s.Coverage.Select(c => (JsonNode)JsonValue.Create(c)!).ToArray()) };
            if (s.Violations.Count > 0)
                o["violations"] = new JsonArray(s.Violations.Select(v => (JsonNode)new JsonObject { ["rule"] = v.Rule, ["detail"] = v.Detail }).ToArray());
            return o.ToJsonString();
        }

        public static void Run(IChaosGame g)
        {
            string? line;
            while ((line = Console.ReadLine()) != null)
            {
                if (string.IsNullOrWhiteSpace(line)) continue;
                JsonNode? m; try { m = JsonNode.Parse(line); } catch { continue; }
                string cmd = m?["cmd"]?.GetValue<string>() ?? "";
                string reply;
                try
                {
                    switch (cmd)
                    {
                        case "hello":
                            reply = new JsonObject { ["ok"] = true, ["game"] = g.Name, ["deterministic"] = g.Deterministic,
                                ["scenarios"] = new JsonArray(g.Scenarios.Select(x => (JsonNode)JsonValue.Create(x)!).ToArray()),
                                ["actions"] = new JsonArray(g.Actions.Select(a => (JsonNode)new JsonObject { ["name"] = a.Name, ["weight"] = a.Weight,
                                    ["repeat"] = new JsonArray(a.RepeatMin, a.RepeatMax) }).ToArray()) }.ToJsonString();
                            break;
                        case "reset": reply = Encode(g.Reset(m?["scenario"]?.GetValue<string>() ?? g.Scenarios.FirstOrDefault() ?? "default", m?["seed"]?.GetValue<long>() ?? 0)); break;
                        case "step": reply = Encode(g.Step(m?["action"]?.GetValue<string>() ?? "", m?["repeat"]?.GetValue<int>() ?? 1)); break;
                        case "quit": return;
                        default: reply = new JsonObject { ["ok"] = false, ["error"] = "unknown cmd " + cmd }.ToJsonString(); break;
                    }
                }
                catch (Exception e) { reply = new JsonObject { ["ok"] = false, ["error"] = e.GetType().Name + ": " + e.Message, ["trace"] = e.StackTrace }.ToJsonString(); }
                Console.Out.WriteLine(reply); Console.Out.Flush();
            }
        }
    }
}
