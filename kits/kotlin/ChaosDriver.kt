// ChaosDriver.kt: drop-in driver kit for Kotlin games (chaos.py SIM mode). Pure Kotlin/JVM, no dependencies.
//
// 1. Keep your game's rules in plain Kotlin that can step without Android (a model you update per tick).
// 2. Implement ChaosGame and call runChaosDriver(MyGame()) from a main() that compiles with your logic files, e.g.:
//      kotlinc src/logic/*.kt ../_tools/chaos/kits/kotlin/ChaosDriver.kt chaos/Main.kt -include-runtime -d build/chaos.jar
//      driver = ["java", "-jar", "build/chaos.jar"]
//    (Android Studio ships kotlinc in /Applications/Android Studio.app/Contents/plugins/Kotlin/kotlinc/bin.)
// 3. Run: python3 ../_tools/chaos/chaos.py run chaos.json
// Any exception thrown while stepping becomes {"ok":false} with its stack trace (chaos.py: crash, shrunk, saved).
package chaos

data class ChaosAction(val name: String, val weight: Int = 1, val repeat: IntRange = 1..20)
data class ChaosViolation(val rule: String, val detail: String)
class ChaosStep(
    val state: Map<String, Any?> = emptyMap(),       // shown in bug reports
    val coverage: List<String> = emptyList(),         // what the bot reached ("level:3")
    val violations: List<ChaosViolation> = emptyList(),
    val done: Boolean = false,
)

interface ChaosGame {
    val name: String
    val deterministic: Boolean
    val scenarios: List<String>
    val actions: List<ChaosAction>
    fun reset(scenario: String, seed: Long): ChaosStep
    fun step(action: String, repeat: Int): ChaosStep
}

// ---- minimal JSON (objects of strings/numbers/bools/lists) ----
internal fun jsonOf(v: Any?): String = when (v) {
    null -> "null"
    is String -> "\"" + v.replace("\\", "\\\\").replace("\"", "\\\"").replace("\n", "\\n").replace("\t", "\\t") + "\""
    is Number, is Boolean -> v.toString()
    is Map<*, *> -> v.entries.joinToString(",", "{", "}") { jsonOf(it.key.toString()) + ":" + jsonOf(it.value) }
    is Iterable<*> -> v.joinToString(",", "[", "]") { jsonOf(it) }
    is IntRange -> "[${v.first},${v.last}]"
    else -> jsonOf(v.toString())
}

internal class MiniJson(private val s: String) {
    private var i = 0
    fun parse(): Any? { ws(); return value() }
    private fun ws() { while (i < s.length && s[i].isWhitespace()) i++ }
    private fun value(): Any? {
        ws()
        return when (s[i]) {
            '{' -> { i++; val m = mutableMapOf<String, Any?>(); ws(); if (s[i] == '}') { i++; return m }
                while (true) { ws(); val k = value() as String; ws(); i++; m[k] = value(); ws(); if (s[i++] == '}') break }; m }
            '[' -> { i++; val l = mutableListOf<Any?>(); ws(); if (s[i] == ']') { i++; return l }
                while (true) { l.add(value()); ws(); if (s[i++] == ']') break }; l }
            '"' -> { i++; val b = StringBuilder(); while (s[i] != '"') { if (s[i] == '\\') { i++; b.append(when (s[i]) { 'n' -> '\n'; 't' -> '\t'; else -> s[i] }) } else b.append(s[i]); i++ }; i++; b.toString() }
            't' -> { i += 4; true }
            'f' -> { i += 5; false }
            'n' -> { i += 4; null }
            else -> { val st = i; while (i < s.length && (s[i].isDigit() || s[i] in "+-.eE")) i++; s.substring(st, i).toDouble() }
        }
    }
}

private fun encode(st: ChaosStep): String {
    val o = mutableMapOf<String, Any?>("ok" to true, "state" to st.state, "coverage" to st.coverage, "done" to st.done)
    if (st.violations.isNotEmpty()) o["violations"] = st.violations.map { mapOf("rule" to it.rule, "detail" to it.detail) }
    return jsonOf(o)
}

fun runChaosDriver(game: ChaosGame) {
    val out = System.out
    while (true) {
        val line = readLine() ?: return
        if (line.isBlank()) continue
        @Suppress("UNCHECKED_CAST")
        val msg = try { MiniJson(line).parse() as Map<String, Any?> } catch (e: Exception) { continue }
        val reply = try {
            when (msg["cmd"]) {
                "hello" -> jsonOf(mapOf("ok" to true, "game" to game.name, "deterministic" to game.deterministic, "scenarios" to game.scenarios,
                    "actions" to game.actions.map { mapOf("name" to it.name, "weight" to it.weight, "repeat" to listOf(it.repeat.first, it.repeat.last)) }))
                "reset" -> encode(game.reset(msg["scenario"] as? String ?: game.scenarios.firstOrNull() ?: "default", ((msg["seed"] as? Double) ?: 0.0).toLong()))
                "step" -> encode(game.step(msg["action"] as? String ?: "", ((msg["repeat"] as? Double) ?: 1.0).toInt()))
                "quit" -> return
                else -> jsonOf(mapOf("ok" to false, "error" to "unknown cmd ${msg["cmd"]}"))
            }
        } catch (e: Throwable) {
            jsonOf(mapOf("ok" to false, "error" to e.toString(), "trace" to e.stackTrace.take(12).joinToString("\n")))
        }
        out.println(reply); out.flush()
    }
}
