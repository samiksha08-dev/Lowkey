package com.example.lowkey

import android.os.Bundle
import android.widget.ImageButton
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import androidx.appcompat.widget.SwitchCompat
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat

class AccessibilityActivity : AppCompatActivity() {

    private lateinit var switchTheme: SwitchCompat
    private lateinit var tvThemeStatus: TextView
    private lateinit var rowLightMode: LinearLayout
    private lateinit var rowDarkMode: LinearLayout
    private lateinit var ivLightSelected: ImageView
    private lateinit var ivDarkSelected: ImageView

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        setContentView(R.layout.activity_accessibility)

        ViewCompat.setOnApplyWindowInsetsListener(
            findViewById(R.id.accessibilityRoot)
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

        val btnBack = findViewById<ImageButton>(R.id.btnBackAccessibility)
        switchTheme = findViewById(R.id.switchTheme)
        tvThemeStatus = findViewById(R.id.tvThemeStatus)
        rowLightMode = findViewById(R.id.rowLightMode)
        rowDarkMode = findViewById(R.id.rowDarkMode)
        ivLightSelected = findViewById(R.id.ivLightSelected)
        ivDarkSelected = findViewById(R.id.ivDarkSelected)

        val isDark = ThemeManager.isDarkMode(this)
        switchTheme.isChecked = isDark
        updateThemeIndicators(isDark)

        btnBack.setOnClickListener {
            finish()
        }

        switchTheme.setOnCheckedChangeListener { _, checked ->
            applyThemeChange(checked)
        }

        rowLightMode.setOnClickListener {
            applyThemeChange(false)
        }

        rowDarkMode.setOnClickListener {
            applyThemeChange(true)
        }
    }

    private fun applyThemeChange(isDark: Boolean) {
        if (ThemeManager.isDarkMode(this) == isDark) {
            return
        }

        switchTheme.isChecked = isDark
        updateThemeIndicators(isDark)
        ThemeManager.setDarkMode(this, isDark)
    }

    private fun updateThemeIndicators(isDark: Boolean) {
        tvThemeStatus.setText(
            if (isDark) R.string.theme_status_dark else R.string.theme_status_light
        )

        ivLightSelected.setImageResource(
            if (!isDark) R.drawable.ic_check_circle else R.drawable.ic_radio_unchecked
        )
        ivDarkSelected.setImageResource(
            if (isDark) R.drawable.ic_check_circle else R.drawable.ic_radio_unchecked
        )

        rowLightMode.isSelected = !isDark
        rowDarkMode.isSelected = isDark
    }
}
