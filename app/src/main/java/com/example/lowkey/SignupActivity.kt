
package com.example.lowkey

import android.content.Intent
import android.os.Bundle
import android.text.method.HideReturnsTransformationMethod
import android.text.method.PasswordTransformationMethod
import android.util.Log
import android.widget.Button
import android.widget.EditText
import android.widget.ImageButton
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import com.google.firebase.auth.FirebaseAuth
import com.google.firebase.auth.FirebaseAuthInvalidCredentialsException
import com.google.firebase.auth.FirebaseAuthUserCollisionException
import com.google.firebase.auth.FirebaseAuthWeakPasswordException
import com.google.firebase.auth.userProfileChangeRequest

class SignupActivity : AppCompatActivity() {

    private lateinit var auth: FirebaseAuth

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        setContentView(R.layout.activity_signup)

        auth = FirebaseAuth.getInstance()

        val name = findViewById<EditText>(R.id.etSignupName)
        val email = findViewById<EditText>(R.id.etSignupEmail)
        val password = findViewById<EditText>(R.id.etSignupPassword)
        val confirmPassword =
            findViewById<EditText>(R.id.etSignupConfirmPassword)
        val togglePassword =
            findViewById<ImageButton>(R.id.btnToggleSignupPassword)
        val toggleConfirmPassword =
            findViewById<ImageButton>(R.id.btnToggleSignupConfirmPassword)

        setupPasswordVisibilityToggle(password, togglePassword)
        setupPasswordVisibilityToggle(confirmPassword, toggleConfirmPassword)

        val signupButton = findViewById<Button>(R.id.btnSignupSubmit)
        val loginLink = findViewById<TextView>(R.id.tvGoLogin)

        signupButton.setOnClickListener {

            val nameText = name.text.toString().trim()
            val emailText = email.text.toString().trim()
            val passwordText = password.text.toString()
            val confirmPasswordText = confirmPassword.text.toString()

            when {
                nameText.isEmpty() -> {
                    name.error = "Please enter your name"
                    name.requestFocus()
                }

                emailText.isEmpty() -> {
                    email.error = "Please enter your email"
                    email.requestFocus()
                }

                passwordText.isEmpty() -> {
                    password.error = "Please enter a password"
                    password.requestFocus()
                }

                passwordText.length < 6 -> {
                    password.error =
                        "Password must be at least 6 characters"
                    password.requestFocus()
                }

                confirmPasswordText.isEmpty() -> {
                    confirmPassword.error =
                        "Please confirm your password"
                    confirmPassword.requestFocus()
                }

                passwordText != confirmPasswordText -> {
                    confirmPassword.error = "Passwords do not match"
                    confirmPassword.requestFocus()
                }

                else -> {
                    signupButton.isEnabled = false

                    auth.createUserWithEmailAndPassword(
                        emailText,
                        passwordText
                    ).addOnCompleteListener(this) { task ->

                        if (task.isSuccessful) {

                            val firebaseUser = auth.currentUser

                            if (firebaseUser == null) {
                                signupButton.isEnabled = true
                                Toast.makeText(
                                    this,
                                    "Account created, but user session was unavailable.",
                                    Toast.LENGTH_LONG
                                ).show()
                                return@addOnCompleteListener
                            }

                            val profileUpdates =
                                userProfileChangeRequest {
                                    displayName = nameText
                                }

                            firebaseUser.updateProfile(profileUpdates)
                                .addOnCompleteListener { profileTask ->

                                    saveProfileLocally(
                                        nameText,
                                        emailText
                                    )

                                    val message = if (profileTask.isSuccessful) {
                                        "Account created successfully!"
                                    } else {
                                        Log.w(
                                            "LOWKEY_AUTH",
                                            "Could not sync display name",
                                            profileTask.exception
                                        )
                                        "Account created. Profile name saved locally."
                                    }

                                    Toast.makeText(
                                        this,
                                        message,
                                        Toast.LENGTH_LONG
                                    ).show()

                                    openDashboard()
                                }

                        } else {
                            signupButton.isEnabled = true

                            val errorMessage = when (task.exception) {
                                is FirebaseAuthUserCollisionException ->
                                    "An account with this email already exists. Please log in."

                                is FirebaseAuthWeakPasswordException ->
                                    "Password is too weak. Please choose a stronger password."

                                is FirebaseAuthInvalidCredentialsException ->
                                    "Please enter a valid email address."

                                else ->
                                    "Account creation failed. Check your internet connection and try again."
                            }

                            Toast.makeText(
                                this,
                                errorMessage,
                                Toast.LENGTH_LONG
                            ).show()
                        }
                    }
                }
            }
        }

        loginLink.setOnClickListener {
            startActivity(Intent(this, LoginActivity::class.java))
        }
    }

    private fun saveProfileLocally(name: String, email: String) {
        val preferences = getSharedPreferences(
            "LowkeyUser",
            MODE_PRIVATE
        )

        preferences.edit()
            .putString("name", name)
            .putString("email", email)
            .putBoolean("isLoggedIn", true)
            .remove("password")
            .apply()
    }

    private fun setupPasswordVisibilityToggle(
        editText: EditText,
        toggleButton: ImageButton
    ) {
        var isVisible = false
        editText.transformationMethod = PasswordTransformationMethod.getInstance()
        toggleButton.setImageResource(R.drawable.ic_visibility_off)
        toggleButton.contentDescription = getString(R.string.show_password)

        toggleButton.setOnClickListener {
            isVisible = !isVisible

            val selectionStart = editText.selectionStart
            val selectionEnd = editText.selectionEnd

            editText.transformationMethod = if (isVisible) {
                HideReturnsTransformationMethod.getInstance()
            } else {
                PasswordTransformationMethod.getInstance()
            }

            val textLength = editText.text?.length ?: 0
            if (selectionStart >= 0 && selectionEnd >= 0) {
                editText.setSelection(
                    selectionStart.coerceAtMost(textLength),
                    selectionEnd.coerceAtMost(textLength)
                )
            }

            toggleButton.setImageResource(
                if (isVisible) R.drawable.ic_visibility else R.drawable.ic_visibility_off
            )
            toggleButton.contentDescription = getString(
                if (isVisible) R.string.hide_password else R.string.show_password
            )
        }
    }

    private fun openDashboard() {
        val intent = Intent(this, DashboardActivity::class.java)
        intent.flags =
            Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TASK

        startActivity(intent)
        finish()
    }
}
