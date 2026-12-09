
package com.example.lowkey

import android.os.Bundle
import android.util.Log
import android.widget.Button
import android.widget.EditText
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import com.google.firebase.auth.EmailAuthProvider
import com.google.firebase.auth.FirebaseAuth
import com.google.firebase.auth.FirebaseAuthInvalidCredentialsException

class ChangePasswordActivity : AppCompatActivity() {

    private lateinit var auth: FirebaseAuth

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        setContentView(R.layout.activity_change_password)

        auth = FirebaseAuth.getInstance()

        val current = findViewById<EditText>(R.id.etCurrentPassword)
        val newPassword = findViewById<EditText>(R.id.etNewPassword)
        val confirm = findViewById<EditText>(R.id.etConfirmPassword)
        val update = findViewById<Button>(R.id.btnUpdatePassword)

        val user = auth.currentUser

        if (user == null || user.email.isNullOrBlank()) {
            Toast.makeText(
                this,
                "Please log in again to change your password.",
                Toast.LENGTH_LONG
            ).show()
            finish()
            return
        }

        update.setOnClickListener {

            val currentText = current.text.toString()
            val newText = newPassword.text.toString()
            val confirmText = confirm.text.toString()

            when {
                currentText.isEmpty() -> {
                    current.error = "Please enter your current password"
                    current.requestFocus()
                    return@setOnClickListener
                }

                newText.length < 6 -> {
                    newPassword.error =
                        "Password must be at least 6 characters"
                    newPassword.requestFocus()
                    return@setOnClickListener
                }

                newText != confirmText -> {
                    confirm.error = "Passwords do not match"
                    confirm.requestFocus()
                    return@setOnClickListener
                }

                currentText == newText -> {
                    newPassword.error =
                        "New password must be different from current password"
                    newPassword.requestFocus()
                    return@setOnClickListener
                }
            }

            update.isEnabled = false

            val credential = EmailAuthProvider.getCredential(
                user.email!!,
                currentText
            )

            // Reauthenticate before changing the password.
            user.reauthenticate(credential)
                .addOnCompleteListener(this) { authTask ->

                    if (!authTask.isSuccessful) {
                        update.isEnabled = true

                        val message = when (authTask.exception) {
                            is FirebaseAuthInvalidCredentialsException ->
                                "Current password is incorrect."

                            else -> {
                                Log.e(
                                    "LOWKEY_AUTH",
                                    "Reauthentication failed",
                                    authTask.exception
                                )
                                "Could not verify your password. Check your connection and try again."
                            }
                        }

                        Toast.makeText(
                            this,
                            message,
                            Toast.LENGTH_LONG
                        ).show()

                        return@addOnCompleteListener
                    }

                    // Update password in Firebase.
                    user.updatePassword(newText)
                        .addOnCompleteListener(this) { passwordTask ->

                            update.isEnabled = true

                            if (passwordTask.isSuccessful) {

                                // Ensure no legacy plaintext password remains.
                                getSharedPreferences(
                                    "LowkeyUser",
                                    MODE_PRIVATE
                                ).edit()
                                    .remove("password")
                                    .apply()

                                Toast.makeText(
                                    this,
                                    "Password updated successfully!",
                                    Toast.LENGTH_LONG
                                ).show()

                                finish()

                            } else {
                                Log.e(
                                    "LOWKEY_AUTH",
                                    "Password update failed",
                                    passwordTask.exception
                                )

                                Toast.makeText(
                                    this,
                                    "Password update failed. Please try again.",
                                    Toast.LENGTH_LONG
                                ).show()
                            }
                        }
                }
        }
    }
}
