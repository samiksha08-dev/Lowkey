
package com.example.lowkey

import android.content.Intent
import android.os.Bundle
import android.text.InputType
import android.util.Log
import android.view.MotionEvent
import android.widget.Button
import android.widget.EditText
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import com.google.firebase.auth.FirebaseAuth
import com.google.firebase.auth.FirebaseAuthInvalidCredentialsException
import com.google.firebase.auth.FirebaseAuthInvalidUserException

class LoginActivity : AppCompatActivity() {

    private lateinit var auth: FirebaseAuth

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        setContentView(R.layout.activity_login)

        auth = FirebaseAuth.getInstance()

        val email = findViewById<EditText>(R.id.etLoginEmail)
        val password = findViewById<EditText>(R.id.etLoginPassword)

        val loginButton = findViewById<Button>(R.id.btnLoginSubmit)
        val signupLink = findViewById<TextView>(R.id.tvGoSignup)

        // PASSWORD SHOW / HIDE
        var passwordVisible = false

        password.setOnTouchListener { _, event ->

            if (event.action == MotionEvent.ACTION_UP) {

                val drawableEnd = password.compoundDrawables[2]

                if (drawableEnd != null &&
                    event.x >= password.width -
                    password.paddingEnd -
                    drawableEnd.bounds.width()
                ) {

                    passwordVisible = !passwordVisible

                    val cursorPosition = password.selectionStart

                    password.inputType = if (passwordVisible) {
                        InputType.TYPE_CLASS_TEXT or
                                InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD
                    } else {
                        InputType.TYPE_CLASS_TEXT or
                                InputType.TYPE_TEXT_VARIATION_PASSWORD
                    }

                    password.setSelection(cursorPosition.coerceAtLeast(0))

                    true
                } else {
                    false
                }

            } else {
                false
            }
        }

        // FIREBASE LOGIN
        loginButton.setOnClickListener {

            val emailText = email.text.toString().trim()
            val passwordText = password.text.toString()

            if (emailText.isEmpty()) {
                email.error = "Please enter your email"
                email.requestFocus()
                return@setOnClickListener
            }

            if (passwordText.isEmpty()) {
                password.error = "Please enter your password"
                password.requestFocus()
                return@setOnClickListener
            }

            loginButton.isEnabled = false

            auth.signInWithEmailAndPassword(
                emailText,
                passwordText
            ).addOnCompleteListener(this) { task ->

                if (task.isSuccessful) {

                    val firebaseUser = auth.currentUser

                    if (firebaseUser == null) {
                        loginButton.isEnabled = true

                        Toast.makeText(
                            this,
                            "Login succeeded, but user session is unavailable.",
                            Toast.LENGTH_LONG
                        ).show()

                        return@addOnCompleteListener
                    }

                    // Save profile and session information locally.
                    // Never save the account password here.
                    val preferences = getSharedPreferences(
                        "LowkeyUser",
                        MODE_PRIVATE
                    )

                    val editor = preferences.edit()
                        .putString(
                            "email",
                            firebaseUser.email ?: emailText
                        )
                        .putBoolean("isLoggedIn", true)
                        .remove("password")

                    firebaseUser.displayName
                        ?.takeIf { it.isNotBlank() }
                        ?.let { editor.putString("name", it) }

                    editor.apply()

                    Toast.makeText(
                        this,
                        "Login successful!",
                        Toast.LENGTH_SHORT
                    ).show()

                    val intent = Intent(
                        this,
                        DashboardActivity::class.java
                    ).apply {
                        flags =
                            Intent.FLAG_ACTIVITY_NEW_TASK or
                                    Intent.FLAG_ACTIVITY_CLEAR_TASK
                    }

                    startActivity(intent)
                    finish()

                } else {

                    loginButton.isEnabled = true

                    val errorMessage = when (task.exception) {
                        is FirebaseAuthInvalidUserException ->
                            "No Firebase account found. Please sign up first."

                        is FirebaseAuthInvalidCredentialsException ->
                            "Incorrect email or password."

                        else -> {
                            Log.e(
                                "LOWKEY_AUTH",
                                "Firebase login failed",
                                task.exception
                            )

                            "Login failed. Check your connection and credentials."
                        }
                    }

                    Toast.makeText(
                        this,
                        errorMessage,
                        Toast.LENGTH_LONG
                    ).show()
                }
            }
        }

        // SIGNUP NAVIGATION
        signupLink.setOnClickListener {
            startActivity(
                Intent(this, SignupActivity::class.java)
            )
        }
    }
}
