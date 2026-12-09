package com.example.lowkey.security

/**
 * Combines the suspicion score of many 10-second windows into one decision.
 *
 * Suspicion convention: HIGHER = more suspicious.
 * (If your model gives "lower = more anomalous", like Isolation Forest, convert
 *  first, e.g. suspicion = anomalyThreshold - rawScore.)
 *
 * Usage in SecurityManager, after every window is scored:
 *     val avg = trustMeter.addWindow(suspicion)
 *     when (trustMeter.state()) { ... }
 */
class TrustMeter(
    private val windowCount: Int = 12,          // 12 windows = 2 minutes
    private val verifyThreshold: Float,         // average above this -> NEEDS_VERIFICATION
    private val suspiciousThreshold: Float,     // average above this -> SUSPICIOUS
    private val minWindowsBeforeDecision: Int = 6
) {
    enum class State { GENUINE, NEEDS_VERIFICATION, SUSPICIOUS }

    private val recent = ArrayDeque<Float>()

    /** Add one window's suspicion score. Returns the current average (or null if too few windows). */
    @Synchronized
    fun addWindow(suspicion: Float): Float? {
        recent.addLast(suspicion)
        while (recent.size > windowCount) recent.removeFirst()
        return average()
    }

    @Synchronized
    fun average(): Float? =
        if (recent.size < minWindowsBeforeDecision) null else recent.sum() / recent.size

    @Synchronized
    fun state(): State {
        val avg = average() ?: return State.GENUINE   // not enough data yet -> do not lock the owner out
        return when {
            avg >= suspiciousThreshold -> State.SUSPICIOUS
            avg >= verifyThreshold -> State.NEEDS_VERIFICATION
            else -> State.GENUINE
        }
    }

    /** Call after the owner verifies (PIN/fingerprint) or when monitoring restarts. */
    @Synchronized
    fun reset() = recent.clear()
}