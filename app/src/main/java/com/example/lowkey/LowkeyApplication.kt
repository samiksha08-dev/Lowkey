package com.example.lowkey

import android.app.Application
import com.example.lowkey.theme.ThemeManager

class LowkeyApplication : Application() {

    override fun onCreate() {
        super.onCreate()
        ThemeManager.applySavedTheme(this)
    }
}
