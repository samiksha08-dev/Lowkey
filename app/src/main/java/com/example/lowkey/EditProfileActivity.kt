package com.example.lowkey

import android.content.Intent
import android.os.Bundle
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat

class EditProfileActivity : AppCompatActivity() {

    private lateinit var accessibilitySummary: TextView

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        setContentView(R.layout.activity_edit_profile)

        ViewCompat.setOnApplyWindowInsetsListener(
            findViewById(R.id.editProfileRoot)
        ) { view, insets ->
            val systemBars = insets.getInsets(
                WindowInsetsCompat.Type.systemBars()
            )
            view.setPadding(
                systemBars.left,
                systemBars.top,
                systemBars.right,
                systemBars.bottom
            )
            insets
        }

        val nameField =
            findViewById<EditText>(R.id.etEditName)

        val emailField =
            findViewById<EditText>(R.id.etEditEmail)

        val saveButton =
            findViewById<Button>(R.id.btnSaveProfile)

        val cancelButton =
            findViewById<Button>(R.id.btnCancelEdit)

        val accessibilityRow =
            findViewById<LinearLayout>(R.id.rowAccessibilitySettings)

        accessibilitySummary =
            findViewById(R.id.tvEditAccessibilitySummary)

        val preferences = getSharedPreferences(
            "LowkeyUser",
            MODE_PRIVATE
        )

        // Load existing information
        if (savedInstanceState == null) {
            nameField.setText(
                preferences.getString("name", "")
            )

            emailField.setText(
                preferences.getString("email", "")
            )
        }

        updateAccessibilitySummary()

        // Save changes
        saveButton.setOnClickListener {

            val name = nameField.text.toString().trim()
            val email = emailField.text.toString().trim()

            if (name.isEmpty()) {
                nameField.error = "Please enter your name"
                nameField.requestFocus()
                return@setOnClickListener
            }

            if (email.isEmpty()) {
                emailField.error = "Please enter your email"
                emailField.requestFocus()
                return@setOnClickListener
            }

            preferences.edit()
                .putString("name", name)
                .putString("email", email)
                .apply()

            finish()
        }

        // Cancel
        cancelButton.setOnClickListener {
            finish()
        }

        // Accessibility & Appearance
        accessibilityRow.setOnClickListener {
            startActivity(
                Intent(this, AccessibilityActivity::class.java)
            )
        }
    }

    override fun onResume() {
        super.onResume()
        if (::accessibilitySummary.isInitialized) {
            updateAccessibilitySummary()
        }
    }

    private fun updateAccessibilitySummary() {
        val isDark = ThemeManager.isDarkMode(this)
        accessibilitySummary.setText(
            if (isDark) {
                R.string.accessibility_row_subtitle_dark
            } else {
                R.string.accessibility_row_subtitle_light
            }
        )
    }
}
