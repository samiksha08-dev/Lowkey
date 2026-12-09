package com.example.lowkey.security

class SecurityManager {

    companion object {
        const val FROZEN_RF_THRESHOLD = 0.7421402995903369
    }

    enum class SecurityState {
        GENUINE,
        NEEDS_VERIFICATION,
        SUSPICIOUS
    }

    @Volatile
    private var protectionActive = false

    // ---- Legacy single-window & TrustMeter support (preserved for existing test paths) ----
    fun evaluateConfidence(confidence: Float): SecurityState {
        return when {
            confidence >= 0.80f -> SecurityState.GENUINE
            confidence >= 0.50f -> SecurityState.NEEDS_VERIFICATION
            else -> SecurityState.SUSPICIOUS
        }
    }

    private val trustMeter = TrustMeter(
        windowCount = 12,
        verifyThreshold = 0.20f,
        suspiciousThreshold = 0.50f,
        minWindowsBeforeDecision = 6
    )

    /** Call once per scored 10-second window (legacy confidence path). */
    fun evaluateWindow(confidence: Float): SecurityState {
        val suspicion = 1f - confidence.coerceIn(0f, 1f)
        trustMeter.addWindow(suspicion)
        return when (trustMeter.state()) {
            TrustMeter.State.GENUINE -> SecurityState.GENUINE
            TrustMeter.State.NEEDS_VERIFICATION -> SecurityState.NEEDS_VERIFICATION
            TrustMeter.State.SUSPICIOUS -> {
                protectionActive = true
                SecurityState.SUSPICIOUS
            }
        }
    }

    /**
     * Evaluate a 10-second window's Random Forest impostor probability against
     * the frozen threshold (0.7421402995903369).
     *
     * Once protection is activated (SUSPICIOUS), later GENUINE windows do NOT
     * clear it; explicit owner verification (`reset()`) is required.
     */
    @Synchronized
    fun evaluateImpostorProbability(
        impostorProbability: Double,
        threshold: Double = FROZEN_RF_THRESHOLD
    ): SecurityState {
        trustMeter.addWindow(impostorProbability.toFloat().coerceIn(0f, 1f))
        if (impostorProbability >= threshold) {
            protectionActive = true
            return SecurityState.SUSPICIOUS
        }
        return if (protectionActive) {
            SecurityState.SUSPICIOUS
        } else {
            SecurityState.GENUINE
        }
    }

    fun isProtectionActive(): Boolean = protectionActive

    /** Average confidence of the recent windows, or null if there are too few yet. */
    fun averageConfidence(): Float? = trustMeter.average()?.let { 1f - it }

    /** Call after the owner verifies, or when monitoring is switched on again. */
    @Synchronized
    fun reset() {
        protectionActive = false
        trustMeter.reset()
    }

    /** DEBUG ONLY: fills the meter with "impostor" windows to test the overlay. */
    fun debugForceSuspicious(): SecurityState {
        repeat(12) { trustMeter.addWindow(0.9f) }
        return evaluateWindow(0.1f)
    }
}
