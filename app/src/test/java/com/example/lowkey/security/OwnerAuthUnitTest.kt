package com.example.lowkey.security

import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class OwnerAuthUnitTest {

    @After
    fun tearDown() {
        OwnerAuthManager.clearPinRecoveryToken()
    }

    @Test
    fun pinFormatRequiresExactlyFourDigits() {
        assertTrue(OwnerAuthManager.isValidPinFormat("0000"))
        assertTrue(OwnerAuthManager.isValidPinFormat("4829"))
        assertFalse(OwnerAuthManager.isValidPinFormat(""))
        assertFalse(OwnerAuthManager.isValidPinFormat("123"))
        assertFalse(OwnerAuthManager.isValidPinFormat("12345"))
        assertFalse(OwnerAuthManager.isValidPinFormat("12a4"))
        assertFalse(OwnerAuthManager.isValidPinFormat(" 123"))
    }

    @Test
    fun recoveryTokenIsSingleUseAndExpires() {
        val now = 1_000_000L
        val token = OwnerAuthManager.issuePinRecoveryToken(nowMs = now)

        assertFalse(OwnerAuthManager.isPinRecoveryTokenValid(null, nowMs = now))
        assertFalse(OwnerAuthManager.isPinRecoveryTokenValid("wrong-token", nowMs = now))
        assertTrue(OwnerAuthManager.isPinRecoveryTokenValid(token, nowMs = now + 10_000L))

        // Expired token must fail
        assertFalse(OwnerAuthManager.isPinRecoveryTokenValid(token, nowMs = now + 120_001L))

        // Fresh token can be consumed exactly once
        val fresh = OwnerAuthManager.issuePinRecoveryToken(nowMs = now)
        assertTrue(OwnerAuthManager.consumePinRecoveryToken(fresh, nowMs = now + 5_000L))
        assertFalse(OwnerAuthManager.consumePinRecoveryToken(fresh, nowMs = now + 5_001L))
        assertFalse(OwnerAuthManager.isPinRecoveryTokenValid(fresh, nowMs = now + 5_001L))
    }

    @Test
    fun securityManagerLocksOnSuspiciousAndRequiresResetToUnlock() {
        val manager = SecurityManager()
        assertFalse(manager.isProtectionActive())

        assertEquals(
            SecurityManager.SecurityState.GENUINE,
            manager.evaluateImpostorProbability(0.25)
        )
        assertFalse(manager.isProtectionActive())

        assertEquals(
            SecurityManager.SecurityState.SUSPICIOUS,
            manager.evaluateImpostorProbability(SecurityManager.FROZEN_RF_THRESHOLD)
        )
        assertTrue(manager.isProtectionActive())

        // Later genuine windows must NOT unlock without explicit owner verification
        assertEquals(
            SecurityManager.SecurityState.SUSPICIOUS,
            manager.evaluateImpostorProbability(0.05)
        )
        assertTrue(manager.isProtectionActive())

        manager.reset()
        assertFalse(manager.isProtectionActive())
        assertEquals(
            SecurityManager.SecurityState.GENUINE,
            manager.evaluateImpostorProbability(0.05)
        )
    }
}
