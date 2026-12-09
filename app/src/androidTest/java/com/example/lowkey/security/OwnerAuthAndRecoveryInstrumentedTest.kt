package com.example.lowkey.security

import android.content.Context
import android.content.Intent
import android.content.SharedPreferences
import android.view.View
import android.widget.Button
import android.widget.EditText
import android.widget.TextView
import androidx.test.core.app.ActivityScenario
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.example.lowkey.BiometricActivity
import com.example.lowkey.PinActivity
import com.example.lowkey.ProfileActivity
import com.example.lowkey.R
import com.example.lowkey.accelerometer.MonitoringService
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith

/**
 * Verifies owner PIN setup/verification, biometric manifest registration,
 * device-credential recovery gating, missing-PIN blocking, and service cleanup.
 *
 * Always snapshots and restores existing "LowkeyUser" SharedPreferences so no
 * existing user data or credentials on the test device are lost or overwritten.
 */
@RunWith(AndroidJUnit4::class)
class OwnerAuthAndRecoveryInstrumentedTest {

    private lateinit var targetContext: Context
    private lateinit var prefs: SharedPreferences
    private lateinit var snapshot: Map<String, *>

    @Before
    fun snapshotPreferences() {
        targetContext = InstrumentationRegistry.getInstrumentation().targetContext
        prefs = targetContext.getSharedPreferences(OwnerAuthManager.PREFS_NAME, Context.MODE_PRIVATE)
        snapshot = HashMap(prefs.all)
    }

    @After
    fun restorePreferencesAndCleanup() {
        OwnerAuthManager.clearPinRecoveryToken()
        targetContext.stopService(Intent(targetContext, ProtectionOverlayService::class.java))
        targetContext.stopService(Intent(targetContext, MonitoringService::class.java))

        val editor = prefs.edit().clear()
        for ((key, value) in snapshot) {
            when (value) {
                is String -> editor.putString(key, value)
                is Boolean -> editor.putBoolean(key, value)
                is Int -> editor.putInt(key, value)
                is Long -> editor.putLong(key, value)
                is Float -> editor.putFloat(key, value)
                is Set<*> -> {
                    @Suppress("UNCHECKED_CAST")
                    editor.putStringSet(key, value as Set<String>)
                }
            }
        }
        // Keep monitoring OFF after test verification
        editor.putBoolean("isMonitoring", false)
        editor.commit()
    }

    @Test
    fun biometricAndRecoveryActivitiesAreRegisteredInManifest() {
        val pm = targetContext.packageManager
        assertNotNull(
            "BiometricActivity must be registered in AndroidManifest.xml",
            pm.resolveActivity(Intent(targetContext, BiometricActivity::class.java), 0)
        )
        assertNotNull(
            "OwnerBiometricActivity must be registered in AndroidManifest.xml",
            pm.resolveActivity(Intent(targetContext, OwnerBiometricActivity::class.java), 0)
        )
        assertNotNull(
            "PinActivity must be registered in AndroidManifest.xml",
            pm.resolveActivity(Intent(targetContext, PinActivity::class.java), 0)
        )
    }

    @Test
    fun missingPinBlocksMonitoringAndShowsNotSetInProfile() {
        prefs.edit()
            .remove("pin")
            .putBoolean("biometric_enabled", false)
            .putBoolean("isMonitoring", false)
            .commit()

        assertFalse(OwnerAuthManager.hasOwnerPin(targetContext))
        assertFalse(OwnerAuthManager.hasSecureMonitoringCredential(targetContext))

        // Starting MonitoringService without a configured PIN must refuse and keep isMonitoring=false
        targetContext.startService(Intent(targetContext, MonitoringService::class.java))
        Thread.sleep(600)
        assertFalse(
            "Monitoring must remain OFF when no owner PIN is configured",
            prefs.getBoolean("isMonitoring", false)
        )

        ActivityScenario.launch(ProfileActivity::class.java).use { scenario ->
            scenario.onActivity { activity ->
                val pinStatus = activity.findViewById<TextView>(R.id.tvPinStatus).text.toString()
                val bioStatus =
                    activity.findViewById<TextView>(R.id.tvBiometricRowStatus).text.toString()
                assertTrue("Expected Not set PIN label, got: $pinStatus", pinStatus.contains("Not set"))
                assertTrue("Expected Not set biometric label, got: $bioStatus", bioStatus.contains("Not set"))
            }
        }
    }

    @Test
    fun newlyConfiguredAndExistingPinVerificationAndIncorrectPinRejection() {
        // 1. Newly configured PIN via PinActivity
        prefs.edit().remove("pin").commit()

        ActivityScenario.launch(PinActivity::class.java).use { scenario ->
            scenario.onActivity { activity ->
                val etCurrent = activity.findViewById<EditText>(R.id.etCurrentPin)
                val etPin = activity.findViewById<EditText>(R.id.etPin)
                val etConfirm = activity.findViewById<EditText>(R.id.etConfirmPin)
                val btnSave = activity.findViewById<Button>(R.id.btnSavePin)

                assertEquals(View.GONE, etCurrent.visibility)
                etPin.setText("2468")
                etConfirm.setText("2468")
                btnSave.performClick()
            }
        }

        assertTrue(OwnerAuthManager.hasOwnerPin(targetContext))
        assertTrue(OwnerAuthManager.verifyOwnerPin(targetContext, "2468"))
        assertFalse(OwnerAuthManager.verifyOwnerPin(targetContext, "0000"))
        assertFalse(OwnerAuthManager.verifyOwnerPin(targetContext, ""))
        assertTrue(OwnerAuthManager.hasSecureMonitoringCredential(targetContext))

        // 2. ProfileActivity shows Configured status
        ActivityScenario.launch(ProfileActivity::class.java).use { scenario ->
            scenario.onActivity { activity ->
                val pinStatus = activity.findViewById<TextView>(R.id.tvPinStatus).text.toString()
                assertTrue("Expected Configured PIN label, got: $pinStatus", pinStatus.contains("Configured"))
            }
        }

        // 3. Existing PIN update rejects wrong current PIN and accepts exact existing PIN
        val updateIntent = Intent(targetContext, PinActivity::class.java)
        ActivityScenario.launch<PinActivity>(updateIntent).use { scenario ->
            scenario.onActivity { activity ->
                val etCurrent = activity.findViewById<EditText>(R.id.etCurrentPin)
                val etPin = activity.findViewById<EditText>(R.id.etPin)
                val etConfirm = activity.findViewById<EditText>(R.id.etConfirmPin)
                val btnSave = activity.findViewById<Button>(R.id.btnSavePin)

                assertEquals(View.VISIBLE, etCurrent.visibility)

                // Wrong current PIN must NOT update stored PIN
                etCurrent.setText("9999")
                etPin.setText("1357")
                etConfirm.setText("1357")
                btnSave.performClick()

                assertTrue(OwnerAuthManager.verifyOwnerPin(targetContext, "2468"))
                assertFalse(OwnerAuthManager.verifyOwnerPin(targetContext, "1357"))

                // Correct existing PIN allows update
                etCurrent.setText("2468")
                etPin.setText("1357")
                etConfirm.setText("1357")
                btnSave.performClick()
            }
        }
        assertTrue(OwnerAuthManager.verifyOwnerPin(targetContext, "1357"))
    }

    @Test
    fun pinRecoveryRequiresValidDeviceAuthenticatedToken() {
        OwnerAuthManager.saveOwnerPin(targetContext, "5150")

        // Forged / unissued token must NOT bypass current PIN requirement
        val forgedIntent = Intent(targetContext, PinActivity::class.java)
            .putExtra(PinActivity.EXTRA_RECOVERY_TOKEN, "forged-token")
        ActivityScenario.launch<PinActivity>(forgedIntent).use { scenario ->
            scenario.onActivity { activity ->
                assertEquals(
                    View.VISIBLE,
                    activity.findViewById<EditText>(R.id.etCurrentPin).visibility
                )
            }
        }

        // Token issued after Android device authentication allows setting a new PIN once
        val validToken = OwnerAuthManager.issuePinRecoveryToken()
        val recoveryIntent = Intent(targetContext, PinActivity::class.java)
            .putExtra(PinActivity.EXTRA_RECOVERY_TOKEN, validToken)
        ActivityScenario.launch<PinActivity>(recoveryIntent).use { scenario ->
            scenario.onActivity { activity ->
                val etCurrent = activity.findViewById<EditText>(R.id.etCurrentPin)
                val etPin = activity.findViewById<EditText>(R.id.etPin)
                val etConfirm = activity.findViewById<EditText>(R.id.etConfirmPin)
                val btnSave = activity.findViewById<Button>(R.id.btnSavePin)

                assertEquals(View.GONE, etCurrent.visibility)
                etPin.setText("8642")
                etConfirm.setText("8642")
                btnSave.performClick()
            }
        }

        assertTrue(OwnerAuthManager.verifyOwnerPin(targetContext, "8642"))
        assertFalse(OwnerAuthManager.isPinRecoveryTokenValid(validToken))
    }

    @Test
    fun fingerprintReadinessReflectsPreferenceAndDeviceEnrollment() {
        prefs.edit().putBoolean("biometric_enabled", false).commit()
        assertFalse(OwnerAuthManager.isFingerprintUnlockReady(targetContext))

        prefs.edit().putBoolean("biometric_enabled", true).commit()
        assertEquals(
            OwnerAuthManager.isFingerprintEnrolledAndAvailable(targetContext),
            OwnerAuthManager.isFingerprintUnlockReady(targetContext)
        )
    }

    @Test
    fun monitoringOffAndCleanupResetsServiceState() {
        OwnerAuthManager.saveOwnerPin(targetContext, "3579")

        targetContext.startService(Intent(targetContext, MonitoringService::class.java))
        Thread.sleep(600)
        assertTrue(prefs.getBoolean("isMonitoring", false))

        targetContext.stopService(Intent(targetContext, MonitoringService::class.java))
        Thread.sleep(600)
        assertFalse(prefs.getBoolean("isMonitoring", false))
        assertFalse(ProtectionOverlayService.isShowing)
    }
}
