package com.bmahs.agent.net

import android.content.Context
import android.net.nsd.NsdManager
import android.net.nsd.NsdServiceInfo
import android.net.wifi.WifiManager
import android.os.Build
import android.util.Log
import com.bmahs.agent.protocol.BONJOUR_TYPE
import com.bmahs.agent.protocol.OCCUPANCY_EXCLUSIVE
import com.bmahs.agent.protocol.PROTO
import com.bmahs.agent.protocol.DeviceCatalog
import com.bmahs.agent.protocol.MULTICAST_TTL
import com.bmahs.agent.protocol.MULTICAST_V4
import com.bmahs.agent.protocol.QUERY_RETRY_AFTER_MS
import com.bmahs.agent.protocol.REDISCOVER_PERIOD_MS
import com.bmahs.agent.protocol.UDP_PORT
import com.bmahs.agent.protocol.buildQuery
import com.bmahs.agent.protocol.dumps
import com.bmahs.agent.protocol.normalizeOccupancy
import com.bmahs.agent.protocol.parseUdp
import com.bmahs.agent.protocol.str
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import java.net.DatagramPacket
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.MulticastSocket
import java.net.NetworkInterface

class Discovery(
    context: Context,
    var agentId: String,
    var want: String,
    val catalog: DeviceCatalog,
    var enableBonjour: Boolean = true,
) {
    private val app = context.applicationContext
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var socket: MulticastSocket? = null
    private var multicastLock: WifiManager.MulticastLock? = null
    private var recvJob: Job? = null
    private var pruneJob: Job? = null
    private var rediscoverJob: Job? = null
    private var nsdManager: NsdManager? = null
    private var nsdListener: NsdManager.DiscoveryListener? = null
    var onChange: ((String) -> Unit)? = null
    var onRemove: ((String) -> Unit)? = null
    private val bonjourIds = mutableMapOf<String, String>()

    fun start() {
        if (socket != null) return
        val wifi = app.getSystemService(Context.WIFI_SERVICE) as WifiManager
        val lock = wifi.createMulticastLock("bmahs")
        lock.setReferenceCounted(false)
        lock.acquire()
        multicastLock = lock
        val sock = MulticastSocket(null)
        sock.reuseAddress = true
        sock.timeToLive = MULTICAST_TTL
        sock.soTimeout = 1_000
        sock.bind(InetSocketAddress(UDP_PORT))
        val group = InetAddress.getByName(MULTICAST_V4)
        val joined = mutableListOf<String>()
        try {
            val candidates = multicastInterfaces()
            if (candidates.isNotEmpty() && Build.VERSION.SDK_INT >= 24) {
                for (nif in candidates) {
                    runCatching {
                        sock.joinGroup(InetSocketAddress(group, UDP_PORT), nif)
                        joined += nif.name
                    }.onFailure { Log.w(TAG, "join ${nif.name} failed: $it") }
                }
            }
            if (joined.isEmpty()) {
                @Suppress("DEPRECATION")
                sock.joinGroup(group)
                joined += "default"
            }
        } catch (exc: Exception) {
            Log.w(TAG, "join multicast failed: $exc")
            @Suppress("DEPRECATION")
            runCatching { sock.joinGroup(group) }
        }
        Log.i(TAG, "multicast joined ifaces=${joined.joinToString(",")}")
        socket = sock
        recvJob = scope.launch { recvLoop() }
        pruneJob = scope.launch {
            while (isActive) {
                delay(1_000)
                catalog.pruneStale().forEach { device ->
                    Log.i(TAG, "stale drop ${device.rowKey}")
                    onRemove?.invoke(device.rowKey)
                }
            }
        }
        rediscoverJob = scope.launch {
            while (isActive) {
                delay(REDISCOVER_PERIOD_MS)
                Log.d(TAG, "periodic rediscover")
                runCatching { hardRediscover(restartBonjour = false) }
            }
        }
        if (enableBonjour) {
            android.os.Handler(android.os.Looper.getMainLooper()).post { startBonjour() }
        }
        Log.i(TAG, "discovery started agent=$agentId want=$want bonjour=$enableBonjour")
        scope.launch { query() }
    }

    fun close() {
        recvJob?.cancel()
        pruneJob?.cancel()
        rediscoverJob?.cancel()
        stopBonjour()
        val sock = socket
        socket = null
        if (sock != null) {
            leaveAll(sock)
            runCatching { sock.close() }
        }
        multicastLock?.let { if (it.isHeld) it.release() }
        multicastLock = null
    }

    suspend fun query(wantOverride: String? = null) {
        val target = wantOverride ?: want
        Log.i(TAG, "query want=$target")
        val payload = dumps(buildQuery(agentId, target))
        sendRaw(payload)
        delay(QUERY_RETRY_AFTER_MS)
        sendRaw(payload)
    }

    /**
     * 硬恢复：重新拿 MulticastLock、leave+join 组播（失败则重建 socket）、
     * 可选重启 NSD，再发 query。手动扫描与 bmahs_discover 必须走这里。
     */
    suspend fun hardRediscover(wantOverride: String? = null, restartBonjour: Boolean = true) {
        val target = wantOverride ?: want
        Log.i(TAG, "hard rediscover want=$target restartBonjour=$restartBonjour")
        ensureMulticastLock()
        val rejoined = runCatching { rejoinMulticast() }.getOrDefault(false)
        if (!rejoined) {
            Log.w(TAG, "rejoin failed; rebuilding multicast socket")
            runCatching { rebuildSocket() }
        }
        if (restartBonjour && enableBonjour) {
            kotlinx.coroutines.withContext(Dispatchers.Main) {
                stopBonjour()
                startBonjour()
            }
            Log.i(TAG, "bonjour restarted")
        }
        query(target)
    }

    private fun ensureMulticastLock() {
        val lock = multicastLock
        if (lock != null && lock.isHeld) return
        val wifi = app.getSystemService(Context.WIFI_SERVICE) as WifiManager
        val fresh = wifi.createMulticastLock("bmahs")
        fresh.setReferenceCounted(false)
        fresh.acquire()
        multicastLock = fresh
        Log.i(TAG, "multicast lock acquired")
    }

    private fun sendRaw(payload: ByteArray) {
        val sock = socket ?: return
        try {
            val packet = DatagramPacket(
                payload,
                payload.size,
                InetAddress.getByName(MULTICAST_V4),
                UDP_PORT,
            )
            sock.send(packet)
        } catch (exc: Exception) {
            Log.d(TAG, "query send failed: $exc")
        }
    }

    private suspend fun recvLoop() {
        val buf = ByteArray(2048)
        while (scope.isActive) {
            val sock = socket ?: break
            try {
                val packet = DatagramPacket(buf, buf.size)
                sock.receive(packet)
                val data = packet.data.copyOf(packet.length)
                handleDatagram(data)
            } catch (_: java.net.SocketTimeoutException) {
                continue
            } catch (exc: Exception) {
                if (socket == null) break
                Log.d(TAG, "recv failed: $exc")
            }
        }
    }

    private fun handleDatagram(data: ByteArray) {
        val msg = parseUdp(data) ?: return
        when (msg.str("kind")) {
            "query" -> return
            "goodbye" -> {
                val id = msg.str("id") ?: return
                Log.i(TAG, "goodbye $id")
                val removed = catalog.remove(id)
                if (removed != null) onRemove?.invoke(removed.rowKey)
            }
            "announce" -> {
                val id = msg.str("id") ?: return
                if (id == agentId) return
                val device = catalog.upsertAnnounce(msg, "udp")
                Log.i(TAG, "announce ${device.id} type=${device.type} state=${device.state} control=${device.control}")
                onChange?.invoke(device.rowKey)
            }
        }
    }

    private fun startBonjour() {
        val nsd = app.getSystemService(NsdManager::class.java) ?: return
        nsdManager = nsd
        val listener = object : NsdManager.DiscoveryListener {
            override fun onStartDiscoveryFailed(serviceType: String?, errorCode: Int) {
                Log.w(TAG, "bonjour start failed $errorCode")
            }
            override fun onStopDiscoveryFailed(serviceType: String?, errorCode: Int) {}
            override fun onDiscoveryStarted(serviceType: String?) {}
            override fun onDiscoveryStopped(serviceType: String?) {}
            override fun onServiceLost(serviceInfo: NsdServiceInfo?) {
                val name = serviceInfo?.serviceName ?: return
                val key = bonjourIds.remove(name) ?: return
                val removed = catalog.bonjourGone(key) ?: return
                Log.i(TAG, "bonjour drop ${removed.rowKey}")
                onRemove?.invoke(removed.rowKey)
            }
            override fun onServiceFound(serviceInfo: NsdServiceInfo?) {
                if (serviceInfo == null) return
                nsd.resolveService(
                    serviceInfo,
                    object : NsdManager.ResolveListener {
                        override fun onResolveFailed(serviceInfo: NsdServiceInfo?, errorCode: Int) {}
                        override fun onServiceResolved(resolved: NsdServiceInfo?) {
                            val msg = txtToAnnounce(resolved ?: return) ?: return
                            if (msg.str("id") == agentId) return
                            val device = catalog.upsertAnnounce(msg, "bonjour")
                            resolved.serviceName?.let { bonjourIds[it] = device.rowKey }
                            Log.i(TAG, "announce ${device.id} source=bonjour")
                            onChange?.invoke(device.rowKey)
                        }
                    },
                )
            }
        }
        nsdListener = listener
        runCatching { nsd.discoverServices(BONJOUR_TYPE, NsdManager.PROTOCOL_DNS_SD, listener) }
    }

    private fun stopBonjour() {
        val nsd = nsdManager
        val listener = nsdListener
        nsdListener = null
        nsdManager = null
        if (nsd != null && listener != null) {
            runCatching { nsd.stopServiceDiscovery(listener) }
        }
    }

    private fun leaveAll(sock: MulticastSocket) {
        val group = InetAddress.getByName(MULTICAST_V4)
        if (Build.VERSION.SDK_INT >= 24) {
            for (nif in multicastInterfaces()) {
                runCatching {
                    sock.leaveGroup(InetSocketAddress(group, UDP_PORT), nif)
                }
            }
        }
        @Suppress("DEPRECATION")
        runCatching { sock.leaveGroup(group) }
    }

    /** Leave then join on every iface. Returns true if at least one join succeeded. */
    private fun rejoinMulticast(): Boolean {
        val sock = socket ?: return false
        val group = InetAddress.getByName(MULTICAST_V4)
        leaveAll(sock)
        val joined = mutableListOf<String>()
        if (Build.VERSION.SDK_INT >= 24) {
            for (nif in multicastInterfaces()) {
                runCatching {
                    sock.joinGroup(InetSocketAddress(group, UDP_PORT), nif)
                    joined += nif.name
                }.onFailure { Log.w(TAG, "rejoin ${nif.name} failed: $it") }
            }
        }
        if (joined.isEmpty()) {
            @Suppress("DEPRECATION")
            runCatching {
                sock.joinGroup(group)
                joined += "default"
            }
        }
        Log.i(TAG, "rejoin multicast ifaces=${joined.joinToString(",")}")
        return joined.isNotEmpty()
    }

    private fun rebuildSocket() {
        val old = socket
        socket = null
        if (old != null) {
            leaveAll(old)
            runCatching { old.close() }
        }
        val sock = MulticastSocket(null)
        sock.reuseAddress = true
        sock.timeToLive = MULTICAST_TTL
        sock.soTimeout = 1_000
        sock.bind(InetSocketAddress(UDP_PORT))
        val group = InetAddress.getByName(MULTICAST_V4)
        val joined = mutableListOf<String>()
        if (Build.VERSION.SDK_INT >= 24) {
            for (nif in multicastInterfaces()) {
                runCatching {
                    sock.joinGroup(InetSocketAddress(group, UDP_PORT), nif)
                    joined += nif.name
                }
            }
        }
        if (joined.isEmpty()) {
            @Suppress("DEPRECATION")
            runCatching {
                sock.joinGroup(group)
                joined += "default"
            }
        }
        socket = sock
        Log.i(TAG, "socket rebuilt ifaces=${joined.joinToString(",")}")
    }

    private fun multicastInterfaces(): List<NetworkInterface> {
        return NetworkInterface.getNetworkInterfaces()?.toList().orEmpty().filter { nif ->
            runCatching {
                nif.isUp && !nif.isLoopback && nif.supportsMulticast() &&
                    nif.inetAddresses.toList().any { addr ->
                        !addr.isLoopbackAddress && addr.hostAddress?.contains(':') != true
                    }
            }.getOrDefault(false)
        }
    }

    private fun txtToAnnounce(info: NsdServiceInfo): JsonObject? {
        val txt = mutableMapOf<String, String>()
        info.attributes?.forEach { (k, v) ->
            txt[k] = v?.toString(Charsets.UTF_8) ?: ""
        }
        val id = txt["id"].orEmpty()
        if (id.isBlank()) return null
        // Prefer NSD-resolved host over possibly stale TXT ip.
        val host = info.host?.hostAddress
        val ip = when {
            !host.isNullOrBlank() && ':' !in host -> host
            else -> txt["ip"]
        }
        val ipv6 = when {
            !host.isNullOrBlank() && ':' in host -> host.substringBefore('%')
            else -> txt["ipv6"]
        }
        val port = if (info.port > 0) info.port else txt["port"]?.toIntOrNull()
        val control = when {
            !ip.isNullOrBlank() && port != null -> "tcp://$ip:$port"
            !ipv6.isNullOrBlank() && port != null -> "tcp://[$ipv6]:$port"
            else -> txt["control"].orEmpty()
        }
        val capsRaw = txt["capabilities"] ?: txt["caps"].orEmpty()
        val caps = capsRaw.split(",").map { it.trim() }.filter { it.isNotEmpty() }
        val secRaw = txt["security"] ?: txt["sec"].orEmpty()
        val secParts = secRaw.split(",").map { it.trim() }.filter { it.isNotEmpty() }
        val scope = secParts.getOrNull(0)?.ifBlank { "lan" } ?: "lan"
        val auth = secParts.getOrNull(1)?.ifBlank { "none" } ?: "none"
        val occupancy = if (secParts.size >= 3) {
            normalizeOccupancy(secParts[2])
        } else {
            OCCUPANCY_EXCLUSIVE
        }
        return buildJsonObject {
            put("version", JsonPrimitive(1))
            put("v", JsonPrimitive(1))
            put("protocol", JsonPrimitive(txt["protocol"] ?: txt["proto"] ?: PROTO))
            put("proto", JsonPrimitive(txt["protocol"] ?: txt["proto"] ?: PROTO))
            put("kind", JsonPrimitive("announce"))
            put("timestamp", JsonPrimitive(0))
            put("ts", JsonPrimitive(0))
            put("id", JsonPrimitive(id))
            put("type", JsonPrimitive(txt["type"].orEmpty()))
            put("service", JsonPrimitive(txt["service"] ?: txt["svc"].orEmpty()))
            put("svc", JsonPrimitive(txt["service"] ?: txt["svc"].orEmpty()))
            put("name", JsonPrimitive(txt["name"] ?: info.serviceName))
            txt["summary"]?.takeIf { it.isNotBlank() }?.let { put("summary", JsonPrimitive(it)) }
            txt["hint"]?.takeIf { it.isNotBlank() }?.let { put("hint", JsonPrimitive(it)) }
            put("model", JsonPrimitive(txt["model"].orEmpty()))
            if (!ip.isNullOrBlank()) put("ip", JsonPrimitive(ip))
            if (!ipv6.isNullOrBlank()) put("ipv6", JsonPrimitive(ipv6))
            if (port != null) put("port", JsonPrimitive(port))
            put("control", JsonPrimitive(control))
            put("capabilities", kotlinx.serialization.json.buildJsonArray { caps.forEach { add(JsonPrimitive(it)) } })
            put("caps", kotlinx.serialization.json.buildJsonArray { caps.forEach { add(JsonPrimitive(it)) } })
            put(
                "sec",
                buildJsonObject {
                    put("scope", JsonPrimitive(scope))
                    put("auth", JsonPrimitive(auth))
                    put("occupancy", JsonPrimitive(occupancy))
                },
            )
            put(
                "security",
                buildJsonObject {
                    put("scope", JsonPrimitive(scope))
                    put("auth", JsonPrimitive(auth))
                    put("occupancy", JsonPrimitive(occupancy))
                },
            )
            put("state", JsonPrimitive(txt["state"] ?: "online"))
            put("event", JsonPrimitive(txt["event"].orEmpty()))
            put("busy", JsonPrimitive(txt["busy"] in setOf("1", "true", "True")))
            txt["holder"]?.let { if (it.isNotBlank()) put("holder", JsonPrimitive(it)) }
            txt["hb"]?.toDoubleOrNull()?.takeIf { it > 0 }?.let { put("hb", JsonPrimitive(it)) }
        }
    }

    companion object {
        private const val TAG = "bmahs.discover"
    }
}
