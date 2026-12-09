package com.example.lowkey.security

import android.app.KeyguardManager
import android.content.Context
import android.content.SharedPreferences
import android.os.Build
import androidx.biometric.BiometricManager
import java.security.MessageDigest
import java.util.UUID

/**
 * Single source of truth for owner unlock credentials and recovery checks.
 *
 * Uses the existing "LowkeyUser" SharedPreferences keys ("pin", "biometric_enabled")
 * so existing user data and login/signup credentials remain completely intact.
 * Never logs or exposes PINs or account passwords.
 */
object OwnerAuthManager {

    const val PREFS_NAME = "LowkeyUser"
    private const val KEY_PIN = "pin"
    private const val KEY_BIOMETRIC_ENABLED = "biometric_enabled"
    private const val RECOVERY_TOKEN_TTL_MS = 120_000L

    private val pinPattern = Regex("^\\d{4}$")

    private val recoveryLock = Any()
    private var activeRecoveryToken: String? = null
    private var activeRecoveryExpiresAtMs: Long = 0L

    private fun prefs(context: Context): SharedPreferences {
        return context.applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
    }

    fun isValidPinFormat(pin: String): Boolean = pinPattern.matches(pin)

    fun hasOwnerPin(context: Context): Boolean {
        val storedPin = prefs(context).getString(KEY_PIN, null) ?: return false
        return isValidPinFormat(storedPin)
    }

    fun saveOwnerPin(context: Context, newPin: String): Boolean {
        if (!isValidPinFormat(newPin)) return false
        return prefs(context)
            .edit()
            .putString(KEY_PIN, newPin)
            .commit()
    }

    fun verifyOwnerPin(context: Context, candidatePin: String): Boolean {
        if (!isValidPinFormat(candidatePin)) return false
        val storedPin = prefs(context).getString(KEY_PIN, null) ?: return false
        if (!isValidPinFormat(storedPin)) return false
        return MessageDigest.isEqual(
            storedPin.toByteArray(Charsets.UTF_8),
            candidatePin.toByteArray(Charsets.UTF_8)
        )
    }

    fun isBiometricEnabled(context: Context): Boolean {
        return prefs(context).getBoolean(KEY_BIOMETRIC_ENABLED, false)
    }

    fun setBiometricEnabled(context: Context, enabled: Boolean): Boolean {
        return prefs(context)
            .edit()
            .putBoolean(KEY_BIOMETRIC_ENABLED, enabled)
            .commit()
    }

    fun getBiometricCapability(context: Context): Int {
        return BiometricManager.from(context.applicationContext)
            .canAuthenticate(BiometricManager.Authenticators.BIOMETRIC_STRONG)
    }

    fun isFingerprintEnrolledAndAvailable(context: Context): Boolean {
        return getBiometricCapability(context) == BiometricManager.BIOMETRIC_SUCCESS
    }

    fun isFingerprintUnlockReady(context: Context): Boolean {
        return isBiometricEnabled(context) && isFingerprintEnrolledAndAvailable(context)
    }

    fun isDeviceCredentialAvailable(context: Context): Boolean {
        val appContext = context.applicationContext
        val keyguardManager =
            appContext.getSystemService(Context.KEYGUARD_SERVICE) as? KeyguardManager
        if (keyguardManager?.isDeviceSecure == true) {
            return true
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            val status = BiometricManager.from(appContext).canAuthenticate(
                BiometricManager.Authenticators.DEVICE_CREDENTIAL
            )
            if (status == BiometricManager.BIOMETRIC_SUCCESS) {
                return true
            }
        }
        return false
    }

    /**
     * Monitoring requires a configured 4-digit owner PIN so the user always has a
     * verified app credential (with optional fingerprint and device-lock recovery).
     */
    fun hasSecureMonitoringCredential(context: Context): Boolean {
        return hasOwnerPin(context)
    }

    fun issuePinRecoveryToken(nowMs: Long = System.currentTimeMillis()): String {
        synchronized(recoveryLock) {
            val token = UUID.randomUUID().toString()
            activeRecoveryToken = token
            activeRecoveryExpiresAtMs = nowMs + RECOVERY_TOKEN_TTL_MS
            return token
        }
    }

    fun isPinRecoveryTokenValid(
        token: String?,
        nowMs: Long = System.currentTimeMillis()
    ): Boolean {
        if (token.isNullOrBlank()) return false
        synchronized(recoveryLock) {
            val current = activeRecoveryToken ?: return false
            if (nowMs > activeRecoveryExpiresAtMs) {
                activeRecoveryToken = null
                activeRecoveryExpiresAtMs = 0L
                return false
            }
            return MessageDigest.isEqual(
                current.toByteArray(Charsets.UTF_8),
                token.toByteArray(Charsets.UTF_8)
            )
        }
    }

    fun consumePinRecoveryToken(
        token: String?,
        nowMs: Long = System.currentTimeMillis()
    ): Boolean {
        if (token.isNullOrBlank()) return false
        synchronized(recoveryLock) {
            val current = activeRecoveryToken ?: return false
            val valid = nowMs <= activeRecoveryExpiresAtMs &&
                MessageDigest.isEqual(
                    current.toByteArray(Charsets.UTF_8),
                    token.toByteArray(Charsets.UTF_8)
                )
            if (valid || nowMs > activeRecoveryExpiresAtMs) {
                activeRecoveryToken = null
                activeRecoveryExpiresAtMs = 0L
            }
            return valid
        }
    }

    fun clearPinRecoveryToken() {
        synchronized(recoveryLock) {
            activeRecoveryToken = null
            activeRecoveryExpiresAtMs = 0L
        }
    }
}
