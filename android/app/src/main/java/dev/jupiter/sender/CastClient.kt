package dev.jupiter.sender

import android.util.Log
import java.io.IOException
import java.io.OutputStream
import java.net.InetSocketAddress
import java.net.Socket
import java.util.concurrent.atomic.AtomicBoolean

private const val TAG = "Jupiter/Client"

/**
 * Raw TCP client: connects out to the receiver and writes the H.264
 * Annex-B stream straight through, no framing.
 *
 * The Linux receiver is the TCP *server* (see linux/jupiter/receiver.py)
 * so its address can be discovered via a QR code shown on screen -- the
 * phone is the side with a camera, so it should be the side that connects
 * out to whatever it scans, not the side waiting to be found.
 */
class CastClient(private val host: String, private val port: Int) {
    private var socket: Socket? = null
    private var out: OutputStream? = null
    private val connected = AtomicBoolean(false)
    private val writeLock = Any()

    /** Blocking; call from a background thread. */
    fun connect(): Boolean {
        return try {
            val s = Socket()
            s.tcpNoDelay = true
            s.connect(InetSocketAddress(host, port), 5000)
            synchronized(writeLock) {
                socket = s
                out = s.getOutputStream()
            }
            connected.set(true)
            Log.i(TAG, "Connected to $host:$port")
            true
        } catch (e: IOException) {
            Log.e(TAG, "Failed to connect to $host:$port: ${e.message}")
            false
        }
    }

    /** Drops the frame silently once the connection has failed. */
    fun sendFrame(data: ByteArray, offset: Int, length: Int) {
        if (!connected.get()) return
        synchronized(writeLock) {
            val stream = out ?: return
            try {
                stream.write(data, offset, length)
                stream.flush()
            } catch (e: IOException) {
                Log.e(TAG, "Lost connection to $host:$port: ${e.message}")
                connected.set(false)
            }
        }
    }

    fun disconnect() {
        connected.set(false)
        synchronized(writeLock) {
            try { out?.close() } catch (_: IOException) {}
            try { socket?.close() } catch (_: IOException) {}
            out = null
            socket = null
        }
    }
}
