package com.example.lowkey

import android.os.Bundle
import android.widget.Button
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import androidx.appcompat.widget.SwitchCompat
import androidx.biometric.BiometricManager
import androidx.biometric.BiometricPrompt
import androidx.core.content.ContextCompat
import com.example.lowkey.security.OwnerAuthManager

class BiometricActivity : AppCompatActivity() {

    private lateinit var biometricSwitch: SwitchCompat
    private lateinit var statusText: TextView
    private lateinit var biometricPrompt: BiometricPrompt
    private lateinit var promptInfo: BiometricPrompt.PromptInfo
    private var suppressSwitchCallback = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        setContentView(R.layout.activity_biometric)

        biometricSwitch = findViewById(R.id.switchBiometric)
        statusText = findViewById(R.id.tvBiometricStatus)
        val testButton = findViewById<Button>(R.id.btnTestBiometric)

        refreshBiometricStatus()

        val executor = ContextCompat.getMainExecutor(this)

        biometricPrompt = BiometricPrompt(
            this,
            executor,
            object : BiometricPrompt.AuthenticationCallback() {

                override fun onAuthenticationSucceeded(
                    result: BiometricPrompt.AuthenticationResult
                ) {
                    super.onAuthenticationSucceeded(result)
                    OwnerAuthManager.setBiometricEnabled(this@BiometricActivity, true)
                    refreshBiometricStatus()
                    Toast.makeText(
                        this@BiometricActivity,
                        "Biometric enabled successfully",
                        Toast.LENGTH_SHORT
                    ).show()
                }

                override fun onAuthenticationFailed() {
                    super.onAuthenticationFailed()
                    Toast.makeText(
                        this@BiometricActivity,
                        "Fingerprint not recognised",
                        Toast.LENGTH_SHORT
                    ).show()
                }

                override fun onAuthenticationError(
                    errorCode: Int,
                    errString: CharSequence
                ) {
                    super.onAuthenticationError(errorCode, errString)
                    refreshBiometricStatus()
                    Toast.makeText(
                        this@BiometricActivity,
                        errString,
                        Toast.LENGTH_SHORT
                    ).show()
                }
            }
        )

        promptInfo = BiometricPrompt.PromptInfo.Builder()
            .setTitle("Verify your identity")
            .setSubtitle("Use your fingerprint to enable LOWKEY biometric unlock")
            .setAllowedAuthenticators(BiometricManager.Authenticators.BIOMETRIC_STRONG)
            .setNegativeButtonText("Cancel")
            .build()

        biometricSwitch.setOnCheckedChangeListener { _, checked ->
            if (suppressSwitchCallback) return@setOnCheckedChangeListener

            if (checked) {
                when (OwnerAuthManager.getBiometricCapability(this)) {
                    BiometricManager.BIOMETRIC_SUCCESS -> {
                        biometricPrompt.authenticate(promptInfo)
                    }

                    BiometricManager.BIOMETRIC_ERROR_NO_HARDWARE -> {
                        setSwitchCheckedSilently(false)
                        Toast.makeText(
                            this,
                            "Biometric hardware not available",
                            Toast.LENGTH_SHORT
                        ).show()
                    }

                    BiometricManager.BIOMETRIC_ERROR_NONE_ENROLLED -> {
                        setSwitchCheckedSilently(false)
                        Toast.makeText(
                            this,
                            "Please register a fingerprint on your phone first",
                            Toast.LENGTH_LONG
                        ).show()
                    }

                    else -> {
                        setSwitchCheckedSilently(false)
                        Toast.makeText(
                            this,
                            "Biometric authentication is unavailable",
                            Toast.LENGTH_SHORT
                        ).show()
                    }
                }
            } else {
                OwnerAuthManager.setBiometricEnabled(this, false)
                refreshBiometricStatus()
                Toast.makeText(
                    this,
                    "Biometric disabled",
                    Toast.LENGTH_SHORT
                ).show()
            }
        }

        testButton.setOnClickListener {
            if (OwnerAuthManager.isFingerprintEnrolledAndAvailable(this)) {
                biometricPrompt.authenticate(promptInfo)
            } else {
                Toast.makeText(
                    this,
                    "Please register a fingerprint on your phone first",
                    Toast.LENGTH_LONG
                ).show()
            }
        }
    }

    override fun onResume() {
        super.onResume()
        refreshBiometricStatus()
    }

    private fun setSwitchCheckedSilently(checked: Boolean) {
        suppressSwitchCallback = true
        biometricSwitch.isChecked = checked
        suppressSwitchCallback = false
    }

    private fun refreshBiometricStatus() {
        val enabled = OwnerAuthManager.isBiometricEnabled(this)
        val enrolled = OwnerAuthManager.isFingerprintEnrolledAndAvailable(this)
        setSwitchCheckedSilently(enabled)
        statusText.text = when {
            enabled && enrolled -> "Biometric unlock is enabled and ready"
            enabled && !enrolled -> "Biometric is enabled, but no fingerprint is enrolled on this device"
            !enrolled -> "No fingerprint enrolled in Android Settings"
            else -> "Biometric is not enabled"
        }
    }
}
