package com.twofassuite.app

import android.annotation.SuppressLint
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.webkit.JavascriptInterface
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.appcompat.app.AppCompatActivity
import androidx.browser.customtabs.CustomTabsIntent

class MainActivity : AppCompatActivity() {

    private lateinit var webView: WebView

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        webView = WebView(this)
        webView.settings.javaScriptEnabled = true
        webView.settings.domStorageEnabled = true
        webView.settings.allowFileAccess = true
        webView.webViewClient = WebViewClient()
        webView.addJavascriptInterface(OAuthBridge(), "AndroidBridge")
        setContentView(webView)
        webView.loadUrl("file:///android_asset/www/index.html")
        handleOAuthIntent(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleOAuthIntent(intent)
    }

    private fun handleOAuthIntent(intent: Intent?) {
        val data: Uri = intent?.data ?: return
        if (data.scheme == "com.twofassuite.app" && data.host == "oauth") {
            val escaped = data.toString().replace("'", "\\'")
            webView.post {
                webView.evaluateJavascript(
                    "window.onOAuthRedirect && window.onOAuthRedirect('$escaped');",
                    null
                )
            }
        }
    }

    inner class OAuthBridge {
        @JavascriptInterface
        fun openSystemBrowser(url: String) {
            runOnUiThread {
                val uri = Uri.parse(url)
                try {
                    CustomTabsIntent.Builder().build().launchUrl(this@MainActivity, uri)
                } catch (_: Exception) {
                    startActivity(Intent(Intent.ACTION_VIEW, uri))
                }
            }
        }
    }
}
