package com.example.lowkey.security

import android.app.KeyguardManager
import android.content.Intent
import android.graphics.Color
import android.os.Build
import android.os.Bundle
import android.util.Log
import android.view.Gravity
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.biometric.BiometricManager
import androidx.biometric.BiometricPrompt
import androidx.core.content.ContextCompat
import com.example.lowkey.PinActivity

/**
 * Full-screen dark verification activity launched from ProtectionOverlayService for:
 *  1) Fingerprint authentication (BIOMETRIC_STRONG) when enrolled and enabled, or
 *  2) Android device credential recovery (device PIN, pattern, or password via
 *     BiometricPrompt DEVICE_CREDENTIAL / KeyguardManager) for forgotten app PINs.
 *
 * Keeps the underlying screen hidden until Android OS authentication succeeds, and
 * restores the protection overlay if cancelled or failed.
 */
class OwnerBiometricActivity : AppCompatActivity() {

    companion object {
        private const val TAG = "LOWKEY_PROTECTION"
        const val ACTION_BIOMETRIC_CANCELLED = "com.example.lowkey.BIOMETRIC_CANCELLED"
        const val EXTRA_AUTH_MODE = "auth_mode"
        const val MODE_BIOMETRIC = "biometric"
        const val MODE_DEVICE_CREDENTIAL_RECOVERY = "device_credential_recovery"
    }

    private var verified = false
    private var authMode = MODE_BIOMETRIC

    private val legacyCredentialLauncher =
        registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
            if (result.resultCode == RESULT_OK) {
                onOwnerAuthenticated(launchPinRecovery = true)
            } else {
                Log.i(TAG, "Legacy device credential verification cancelled or failed")
                cancelAndRestoreOverlay()
            }
        }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        authMode = intent.getStringExtra(EXTRA_AUTH_MODE) ?: MODE_BIOMETRIC

        onBackPressedDispatcher.addCallback(
            this,
            object : OnBackPressedCallback(true) {
                override fun handleOnBackPressed() {
                    cancelAndRestoreOverlay()
                }
            }
        )

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setPadding(64, 64, 64, 64)
            setBackgroundColor(Color.rgb(14, 19, 25))
        }
        val label = TextView(this).apply {
            text = if (authMode == MODE_DEVICE_CREDENTIAL_RECOVERY) {
                "Device Identity Verification\n\nAuthenticate with your Android device PIN, pattern, password, or biometric to unlock and recover your Owner PIN."
            } else {
                "Identity Verification Required\n\nAuthenticate with your fingerprint to unlock."
            }
            textSize = 18f
            setTextColor(Color.WHITE)
            gravity = Gravity.CENTER
        }
        root.addView(label)
        setContentView(root)

        if (authMode == MODE_DEVICE_CREDENTIAL_RECOVERY) {
            startDeviceCredentialAuthentication()
        } else {
            startFingerprintAuthentication()
        }
    }

    private fun startFingerprintAuthentication() {
        if (!OwnerAuthManager.isFingerprintUnlockReady(this)) {
            Log.w(TAG, "Fingerprint unlock unavailable or disabled")
            cancelAndRestoreOverlay()
            return
        }

        val executor = ContextCompat.getMainExecutor(this)
        val prompt = BiometricPrompt(
            this,
            executor,
            object : BiometricPrompt.AuthenticationCallback() {
                override fun onAuthenticationSucceeded(
                    result: BiometricPrompt.AuthenticationResult
                ) {
                    super.onAuthenticationSucceeded(result)
                    onOwnerAuthenticated(launchPinRecovery = false)
                }

                override fun onAuthenticationFailed() {
                    super.onAuthenticationFailed()
                    Log.w(TAG, "Owner fingerprint verification failed")
                    Toast.makeText(
                        this@OwnerBiometricActivity,
                        "Fingerprint not recognised",
                        Toast.LENGTH_SHORT
                    ).show()
                }

                override fun onAuthenticationError(errorCode: Int, errString: CharSequence) {
                    super.onAuthenticationError(errorCode, errString)
                    Log.i(TAG, "Owner fingerprint prompt dismissed (code=$errorCode)")
                    cancelAndRestoreOverlay()
                }
            }
        )

        val promptInfo = BiometricPrompt.PromptInfo.Builder()
            .setTitle("LOWKEY Owner Verification")
            .setSubtitle("Verify your fingerprint to remove screen protection")
            .setAllowedAuthenticators(BiometricManager.Authenticators.BIOMETRIC_STRONG)
            .setNegativeButtonText("Use Owner PIN")
            .build()

        prompt.authenticate(promptInfo)
    }

    private fun startDeviceCredentialAuthentication() {
        if (!OwnerAuthManager.isDeviceCredentialAvailable(this)) {
            Log.w(TAG, "No Android device credential configured for recovery")
            cancelAndRestoreOverlay()
            return
        }

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            val executor = ContextCompat.getMainExecutor(this)
            val prompt = BiometricPrompt(
                this,
                executor,
                object : BiometricPrompt.AuthenticationCallback() {
                    override fun onAuthenticationSucceeded(
                        result: BiometricPrompt.AuthenticationResult
                    ) {
                        super.onAuthenticationSucceeded(result)
                        onOwnerAuthenticated(launchPinRecovery = true)
                    }

                    override fun onAuthenticationFailed() {
                        super.onAuthenticationFailed()
                        Log.w(TAG, "Device credential verification attempt failed")
                    }

                    override fun onAuthenticationError(errorCode: Int, errString: CharSequence) {
                        super.onAuthenticationError(errorCode, errString)
                        Log.i(TAG, "Device credential prompt dismissed (code=$errorCode)")
                        cancelAndRestoreOverlay()
                    }
                }
            )

            val promptInfo = BiometricPrompt.PromptInfo.Builder()
                .setTitle("LOWKEY Owner Recovery")
                .setSubtitle("Authenticate with your device PIN, pattern, password, or biometric")
                .setAllowedAuthenticators(
                    BiometricManager.Authenticators.BIOMETRIC_STRONG or
                        BiometricManager.Authenticators.DEVICE_CREDENTIAL
                )
                .build()

            prompt.authenticate(promptInfo)
        } else {
            val keyguardManager = getSystemService(KEYGUARD_SERVICE) as? KeyguardManager
            @Suppress("DEPRECATION")
            val confirmIntent: Intent? = keyguardManager?.createConfirmDeviceCredentialIntent(
                "LOWKEY Owner Recovery",
                "Confirm your device PIN, pattern, or password to unlock"
            )
            if (confirmIntent != null) {
                legacyCredentialLauncher.launch(confirmIntent)
            } else {
                Log.w(TAG, "Legacy device credential confirmation intent unavailable")
                cancelAndRestoreOverlay()
            }
        }
    }

    private fun onOwnerAuthenticated(launchPinRecovery: Boolean) {
        verified = true
        Log.i(TAG, "Owner authentication succeeded (mode=$authMode); dismissing overlay")
        sendBroadcast(
            Intent(ProtectionOverlayService.ACTION_OWNER_VERIFIED)
                .setPackage(packageName)
        )
        stopService(Intent(this, ProtectionOverlayService::class.java))

        if (launchPinRecovery) {
            val token = OwnerAuthManager.issuePinRecoveryToken()
            val recoveryIntent = Intent(this, PinActivity::class.java)
                .putExtra(PinActivity.EXTRA_RECOVERY_TOKEN, token)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            startActivity(recoveryIntent)
        }

        finish()
    }

    override fun onStop() {
        super.onStop()
        if (!verified && !isFinishing) {
            cancelAndRestoreOverlay()
        }
    }

    private fun cancelAndRestoreOverlay() {
        if (!verified) {
            sendBroadcast(
                Intent(ACTION_BIOMETRIC_CANCELLED).setPackage(packageName)
            )
        }
        finish()
    }
}
