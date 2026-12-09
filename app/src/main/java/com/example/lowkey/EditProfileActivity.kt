
package com.example.lowkey

import android.os.Bundle
import android.util.Log
import android.util.Patterns
import android.widget.Button
import android.widget.EditText
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.edit
import com.google.firebase.auth.FirebaseAuth
import com.google.firebase.auth.FirebaseAuthInvalidCredentialsException
import com.google.firebase.auth.FirebaseAuthRecentLoginRequiredException
import com.google.firebase.auth.FirebaseAuthUserCollisionException
import com.google.firebase.auth.userProfileChangeRequest

class EditProfileActivity : AppCompatActivity() {

    private lateinit var auth: FirebaseAuth

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        setContentView(R.layout.activity_edit_profile)

        auth = FirebaseAuth.getInstance()

        val nameField = findViewById<EditText>(R.id.etEditName)
        val emailField = findViewById<EditText>(R.id.etEditEmail)

        val saveButton = findViewById<Button>(R.id.btnSaveProfile)
        val cancelButton = findViewById<Button>(R.id.btnCancelEdit)

        val user = auth.currentUser

        if (user == null) {
            Toast.makeText(
                this,
                "Please log in again.",
                Toast.LENGTH_LONG
            ).show()
            finish()
            return
        }

        val preferences = getSharedPreferences(
            "LowkeyUser",
            MODE_PRIVATE
        )

        // Load existing profile information
        nameField.setText(
            preferences.getString("name", user.displayName ?: "")
        )

        emailField.setText(
            user.email ?: preferences.getString("email", "")
        )

        saveButton.setOnClickListener {

            val name = nameField.text.toString().trim()
            val newEmail = emailField.text.toString().trim()

            when {
                name.isEmpty() -> {
                    nameField.error = "Please enter your name"
                    nameField.requestFocus()
                    return@setOnClickListener
                }

                newEmail.isEmpty() -> {
                    emailField.error = "Please enter your email"
                    emailField.requestFocus()
                    return@setOnClickListener
                }

                !Patterns.EMAIL_ADDRESS.matcher(newEmail).matches() -> {
                    emailField.error = "Please enter a valid email"
                    emailField.requestFocus()
                    return@setOnClickListener
                }
            }

            saveButton.isEnabled = false

            // Update Firebase display name
            val profileUpdates = userProfileChangeRequest {
                displayName = name
            }

            user.updateProfile(profileUpdates)
                .addOnCompleteListener(this) { profileTask ->

                    if (!profileTask.isSuccessful) {
                        saveButton.isEnabled = true

                        Log.e(
                            "LOWKEY_AUTH",
                            "Profile name update failed",
                            profileTask.exception
                        )

                        Toast.makeText(
                            this,
                            "Could not update your name. Please try again.",
                            Toast.LENGTH_LONG
                        ).show()

                        return@addOnCompleteListener
                    }

                    // Keep the display name locally for the existing Profile UI.
                    preferences.edit {
                        putString("name", name)
                    }

                    val currentEmail = user.email.orEmpty()

                    // No email change requested
                    if (newEmail.equals(currentEmail, ignoreCase = true)) {

                        preferences.edit {
                            putString("email", currentEmail)
                        }

                        saveButton.isEnabled = true

                        Toast.makeText(
                            this,
                            "Profile updated successfully!",
                            Toast.LENGTH_SHORT
                        ).show()

                        finish()
                        return@addOnCompleteListener
                    }

                    // Request email change through Firebase verification.
                    user.verifyBeforeUpdateEmail(newEmail)
                        .addOnCompleteListener(this) { emailTask ->

                            saveButton.isEnabled = true

                            if (emailTask.isSuccessful) {

                                // Firebase changes the email only after
                                // the new address is verified.
                                preferences.edit {
                                    putString("email", currentEmail)
                                }

                                Toast.makeText(
                                    this,
                                    "Name updated. Check your new email address for the verification link.",
                                    Toast.LENGTH_LONG
                                ).show()

                                finish()

                            } else {

                                Log.e(
                                    "LOWKEY_AUTH",
                                    "Email change request failed",
                                    emailTask.exception
                                )

                                val message = when (emailTask.exception) {
                                    is FirebaseAuthRecentLoginRequiredException ->
                                        "Please log in again before changing your email."

                                    is FirebaseAuthUserCollisionException ->
                                        "This email is already associated with another account."

                                    is FirebaseAuthInvalidCredentialsException ->
                                        "Please enter a valid email address."

                                    else ->
                                        "Name updated, but email change failed. Please try again."
                                }

                                Toast.makeText(
                                    this,
                                    message,
                                    Toast.LENGTH_LONG
                                ).show()
                            }
                        }
                }
        }

        cancelButton.setOnClickListener {
            finish()
        }
    }
}
