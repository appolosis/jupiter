package dev.jupiter.sender

import android.content.Intent
import android.media.projection.MediaProjectionManager
import android.net.Uri
import android.os.Bundle
import android.widget.Button
import android.widget.EditText
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import com.journeyapps.barcodescanner.ScanContract
import com.journeyapps.barcodescanner.ScanOptions

class MainActivity : AppCompatActivity() {

    companion object {
        const val DEFAULT_HOST = "127.0.0.1" // USB default, reachable via `adb reverse` on the PC.
        const val DEFAULT_PORT = 9099
        private const val URI_SCHEME = "jupiter"
    }

    private var casting = false
    private lateinit var statusText: TextView
    private lateinit var hostField: EditText
    private lateinit var portField: EditText
    private lateinit var scanButton: Button
    private lateinit var startStopButton: Button

    private val qrScanLauncher = registerForActivityResult(ScanContract()) { result ->
        val contents = result.contents ?: return@registerForActivityResult
        val uri = Uri.parse(contents)
        if (uri.scheme != URI_SCHEME || uri.host == null || uri.port == -1) {
            Toast.makeText(this, "Not a Jupiter QR code", Toast.LENGTH_SHORT).show()
            return@registerForActivityResult
        }
        hostField.setText(uri.host)
        portField.setText(uri.port.toString())
        Toast.makeText(this, "Scanned ${uri.host}:${uri.port}", Toast.LENGTH_SHORT).show()
    }

    private val captureLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult()
    ) { result ->
        if (result.resultCode == RESULT_OK && result.data != null) {
            val host = hostField.text.toString().trim().ifEmpty { DEFAULT_HOST }
            val port = portField.text.toString().toIntOrNull() ?: DEFAULT_PORT
            val intent = Intent(this, CastService::class.java).apply {
                action = CastService.ACTION_START
                putExtra(CastService.EXTRA_RESULT_CODE, result.resultCode)
                putExtra(CastService.EXTRA_RESULT_DATA, result.data)
                putExtra(CastService.EXTRA_HOST, host)
                putExtra(CastService.EXTRA_PORT, port)
            }
            startForegroundService(intent)
            casting = true
            updateUi()
        } else {
            statusText.text = getString(R.string.status_permission_denied)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)

        statusText = findViewById(R.id.tv_status)
        hostField = findViewById(R.id.et_host)
        portField = findViewById(R.id.et_port)
        scanButton = findViewById(R.id.btn_scan)
        startStopButton = findViewById(R.id.btn_start_stop)

        hostField.setText(DEFAULT_HOST)
        portField.setText(DEFAULT_PORT.toString())

        scanButton.setOnClickListener {
            qrScanLauncher.launch(
                ScanOptions()
                    .setDesiredBarcodeFormats(ScanOptions.QR_CODE)
                    .setPrompt("Scan the QR code shown by Jupiter on your PC")
                    .setBeepEnabled(false)
                    .setOrientationLocked(false)
            )
        }

        startStopButton.setOnClickListener {
            if (casting) stopCasting() else startCapturePrompt()
        }

        updateUi()
    }

    private fun startCapturePrompt() {
        val manager = getSystemService(MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
        captureLauncher.launch(manager.createScreenCaptureIntent())
    }

    private fun stopCasting() {
        startService(Intent(this, CastService::class.java).setAction(CastService.ACTION_STOP))
        casting = false
        updateUi()
    }

    private fun updateUi() {
        startStopButton.text = if (casting) getString(R.string.stop) else getString(R.string.start)
        statusText.text = if (casting) getString(R.string.status_casting) else getString(R.string.status_idle)
        hostField.isEnabled = !casting
        portField.isEnabled = !casting
        scanButton.isEnabled = !casting
    }
}
