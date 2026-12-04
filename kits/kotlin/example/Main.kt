// Example + self-test game for the Kotlin kit: planted IndexOutOfBounds at (13,7) after 3+ jumps.
import chaos.*

class GridGame : ChaosGame {
    override val name = "kotlin-example"; override val deterministic = true; override val scenarios = listOf("a")
    override val actions = listOf("l", "r", "u", "d").map { ChaosAction(it, 2, 1..4) } + ChaosAction("jump", 1, 1..1)
    private var x = 0; private var y = 0; private var jumps = 0
    private val cells = IntArray(13)

    override fun reset(scenario: String, seed: Long): ChaosStep { x = 0; y = 0; jumps = 0; return ChaosStep(mapOf("x" to 0, "y" to 0), listOf("cell:0,0")) }

    override fun step(action: String, repeat: Int): ChaosStep {
        repeat(repeat) {
            when (action) { "l" -> x = maxOf(0, x - 1); "r" -> x = minOf(19, x + 1); "u" -> y = maxOf(0, y - 1); "d" -> y = minOf(19, y + 1); else -> jumps++ }
        }
        if (x == 13 && y == 7 && jumps >= 3) cells[x]   // planted crash
        val v = if (x == 19 && y == 19) listOf(ChaosViolation("corner", "stood in the corner")) else emptyList()
        return ChaosStep(mapOf("x" to x, "y" to y), listOf("cell:$x,$y"), v)
    }
}

fun main() = runChaosDriver(GridGame())
