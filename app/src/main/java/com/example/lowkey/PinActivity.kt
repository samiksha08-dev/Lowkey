package com.example.lowkey

import android.app.KeyguardManager
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.view.View
import android.widget.Button
import android.widget.EditText
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.biometric.BiometricManager
import androidx.biometric.BiometricPrompt
import androidx.core.content.ContextCompat
import com.example.lowkey.security.OwnerAuthManager

class PinActivity : AppCompatActivity() {

    companion object {
        const val EXTRA_RECOVERY_TOKEN = "recovery_token"
    }

    private lateinit var tvTitle: TextView
    private lateinit var tvSubtitle: TextView
    private lateinit var etCurrentPin: EditText
    private lateinit var etPin: EditText
    private lateinit var etConfirmPin: EditText
    private lateinit var btnSavePin: Button
    private lateinit var btnRecoverPin: Button

    private var hasExistingPin = false
    private var deviceRecoveryVerified = false
    private var incomingRecoveryToken: String? = null

    private val legacyDeviceAuthLauncher =
        registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
            if (result.resultCode == RESULT_OK) {
                onDeviceAuthenticationVerified()
            } else {
                Toast.makeText(
                    this,
                    "Android device verification required to reset a forgotten PIN",
                    Toast.LENGTH_SHORT
                ).show()
            }
        }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        setContentView(R.layout.activity_pin)

        tvTitle = findViewById(R.id.tvPinTitle)
        tvSubtitle = findViewById(R.id.tvPinSubtitle)
        etCurrentPin = findViewById(R.id.etCurrentPin)
        etPin = findViewById(R.id.etPin)
        etConfirmPin = findViewById(R.id.etConfirmPin)
        btnSavePin = findViewById(R.id.btnSavePin)
        btnRecoverPin = findViewById(R.id.btnRecoverPin)

        incomingRecoveryToken = intent.getStringExtra(EXTRA_RECOVERY_TOKEN)
        deviceRecoveryVerified =
            OwnerAuthManager.isPinRecoveryTokenValid(incomingRecoveryToken)

        hasExistingPin = OwnerAuthManager.hasOwnerPin(this)
        updateUiState()

        btnRecoverPin.setOnClickListener {
            launchAndroidDeviceAuthentication()
        }

        btnSavePin.setOnClickListener {
            val pinText = etPin.text.toString()
            val confirmText = etConfirmPin.text.toString()

            if (hasExistingPin && !deviceRecoveryVerified) {
                val currentText = etCurrentPin.text.toString()
                if (!OwnerAuthManager.verifyOwnerPin(this, currentText)) {
                    etCurrentPin.error = "Incorrect current PIN"
                    etCurrentPin.setText("")
                    etCurrentPin.requestFocus()
                    return@setOnClickListener
                }
            }

            if (!OwnerAuthManager.isValidPinFormat(pinText)) {
                etPin.error = "PIN must be 4 digits"
                etPin.requestFocus()
                return@setOnClickListener
            }

            if (pinText != confirmText) {
                etConfirmPin.error = "PINs do not match"
                etConfirmPin.requestFocus()
                return@setOnClickListener
            }

            if (!OwnerAuthManager.saveOwnerPin(this, pinText)) {
                Toast.makeText(this, "Could not save PIN", Toast.LENGTH_SHORT).show()
                return@setOnClickListener
            }

            if (incomingRecoveryToken != null) {
                OwnerAuthManager.consumePinRecoveryToken(incomingRecoveryToken)
                incomingRecoveryToken = null
            }

            Toast.makeText(this, "Owner PIN saved successfully", Toast.LENGTH_SHORT).show()
            finish()
        }
    }

    override fun onDestroy() {
        if (isFinishing && incomingRecoveryToken != null) {
            OwnerAuthManager.clearPinRecoveryToken()
            incomingRecoveryToken = null
        }
        super.onDestroy()
    }

    private fun updateUiState() {
        when {
            !hasExistingPin -> {
                tvTitle.text = "Set Owner PIN"
                tvSubtitle.text =
                    "Create a 4-digit security PIN used to unlock LOWKEY protection."
                etCurrentPin.visibility = View.GONE
                btnRecoverPin.visibility = View.GONE
                etPin.hint = "Enter 4-digit PIN"
                etConfirmPin.hint = "Confirm 4-digit PIN"
                btnSavePin.text = "SAVE PIN"
            }

            deviceRecoveryVerified -> {
                tvTitle.text = "Reset Owner PIN"
                tvSubtitle.text =
                    "Device identity verified. Enter your new 4-digit Owner PIN."
                etCurrentPin.visibility = View.GONE
                btnRecoverPin.visibility = View.GONE
                etPin.hint = "Enter new 4-digit PIN"
                etConfirmPin.hint = "Confirm new 4-digit PIN"
                btnSavePin.text = "SAVE NEW PIN"
            }

            else -> {
                tvTitle.text = "Update Owner PIN"
                tvSubtitle.text =
                    "Verify your current PIN, or verify your Android device lock to reset a forgotten PIN."
                etCurrentPin.visibility = View.VISIBLE
                btnRecoverPin.visibility = if (OwnerAuthManager.isDeviceCredentialAvailable(this)) {
                    View.VISIBLE
                } else {
                    View.GONE
                }
                etPin.hint = "Enter new 4-digit PIN"
                etConfirmPin.hint = "Confirm new 4-digit PIN"
                btnSavePin.text = "UPDATE PIN"
            }
        }
    }

    private fun launchAndroidDeviceAuthentication() {
        if (!OwnerAuthManager.isDeviceCredentialAvailable(this)) {
            Toast.makeText(
                this,
                "Set a device PIN, pattern, or password in Android Settings first",
                Toast.LENGTH_LONG
            ).show()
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
                        onDeviceAuthenticationVerified()
                    }

                    override fun onAuthenticationError(
                        errorCode: Int,
                        errString: CharSequence
                    ) {
                        super.onAuthenticationError(errorCode, errString)
                        Toast.makeText(
                            this@PinActivity,
                            "Device authentication cancelled",
                            Toast.LENGTH_SHORT
                        ).show()
                    }
                }
            )

            val promptInfo = BiometricPrompt.PromptInfo.Builder()
                .setTitle("Verify Device Identity")
                .setSubtitle("Use your device PIN, pattern, password, or biometric to reset your LOWKEY PIN")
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
                "Verify Device Identity",
                "Confirm your device PIN, pattern, or password to reset your LOWKEY PIN"
            )
            if (confirmIntent != null) {
                legacyDeviceAuthLauncher.launch(confirmIntent)
            } else {
                Toast.makeText(
                    this,
                    "Device credential verification unavailable",
                    Toast.LENGTH_SHORT
                ).show()
            }
        }
    }

    private fun onDeviceAuthenticationVerified() {
        deviceRecoveryVerified = true
        etCurrentPin.setText("")
        etCurrentPin.error = null
        updateUiState()
        Toast.makeText(
            this,
            "Device verified. You can now set a new Owner PIN.",
            Toast.LENGTH_SHORT
        ).show()
    }
}
