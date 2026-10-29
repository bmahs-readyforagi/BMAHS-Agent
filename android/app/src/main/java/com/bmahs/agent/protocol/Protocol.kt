package com.bmahs.agent.protocol

/**
 * BMAHS wire constants. Client speaks `bmahs/1.2` (JSON-RPC 2.0 control
 * channel) while remaining compatible with 1.1 / 1.0 devices, whose control
 * channel keeps the legacy `{action, ok}` envelope (see [protoUsesJsonRpc]).
 */
const val PROTO = "bmahs/1.2"
const val PROTO_V11 = "bmahs/1.1"
const val PROTO_V10 = "bmahs/1.0"
const val PROTO_PREFIX = "bmahs"
const val VERSION = 1

/** JSON-RPC 2.0 control channel (§8). */
const val JSONRPC = "2.0"
const val JSONRPC_MIN_MAJOR = 1
const val JSONRPC_MIN_MINOR = 2

/** BMAHS string code -> JSON-RPC integer code + whether it is retryable (§9.1). */
data class BmahsError(val code: Int, val retryable: Boolean)

val BM_ERRORS: Map<String, BmahsError> = mapOf(
    "parse-error" to BmahsError(-32700, false),
    "invalid-request" to BmahsError(-32600, false),
    "unknown-action" to BmahsError(-32601, false),
    "bad-arg" to BmahsError(-32602, false),
    "internal-error" to BmahsError(-32603, false),
    "occupied" to BmahsError(-32001, true),
    "offline" to BmahsError(-32002, true),
    "busy" to BmahsError(-32003, true),
    "unauthorized" to BmahsError(-32004, false),
    "denied" to BmahsError(-32005, false),
    "bad-state" to BmahsError(-32006, false),
)
val JSONRPC_CODE_TO_BMAHS: Map<Int, String> =
    BM_ERRORS.entries.associate { (name, err) -> err.code to name }
const val MULTICAST_V4 = "239.255.42.42"
const val MULTICAST_V6 = "ff02::4242"
const val UDP_PORT = 5354
const val MULTICAST_TTL = 2
const val MAX_UDP_BYTES = 1400
const val MAX_TCP_BYTES = 1024 * 1024
const val BONJOUR_TYPE = "_bmahs._tcp"
const val DEFAULT_AGENT_ID = "bmahs-android"
const val DEFAULT_LEASE_SEC = 60
const val LEASE_UNLIMITED = 9999
const val LEASE_TTL_MIN = 10
const val LEASE_TTL_MAX = 9999

const val OCCUPANCY_LAST_WINS = "last-wins"
const val OCCUPANCY_EXCLUSIVE = "exclusive"
const val DEFAULT_OCCUPANCY = OCCUPANCY_EXCLUSIVE

/** Force occupy lease into [LEASE_TTL_MIN, min(cap, LEASE_TTL_MAX)]. */
fun clampOccupyTtl(ttl: Int?, cap: Int = DEFAULT_LEASE_SEC): Int {
    val limit = maxOf(LEASE_TTL_MIN, minOf(cap, LEASE_TTL_MAX))
    val lease = ttl ?: DEFAULT_LEASE_SEC
    return minOf(maxOf(lease, LEASE_TTL_MIN), limit)
}

const val HB_DEFAULT_SEC = 5.0
const val STALE_HB_MULT = 12.0
const val STALE_MIN_SEC = 60.0
const val STALE_MAX_SEC = 1800.0
/** Default prune window when a device never announced hb (§4.8). */
const val STALE_AFTER_MS = (STALE_MIN_SEC * 1000).toLong()
/** Bonjour-only fallback when mDNS Removed lags after hard power-off. */
const val BONJOUR_STALE_AFTER_MS = 900_000L
const val QUERY_WAIT_MS = 3_000L
const val QUERY_RETRY_AFTER_MS = 200L
const val REDISCOVER_PERIOD_MS = 30_000L

/** Always-valid control actions even when ops are empty (1.1 baseline). */
val UNIVERSAL_OPS = setOf("describe", "info", "who")
val UNIVERSAL_OPS_EXCLUSIVE = UNIVERSAL_OPS + setOf("register", "occupy", "release")
val READONLY_ACTIONS = setOf("describe", "info", "status", "who", "register", "hello")
val UDP_KINDS = setOf("announce", "query", "goodbye")

fun normalizeOccupancy(raw: Any?): String {
    val text = raw?.toString()?.trim()?.lowercase()?.replace('_', '-') ?: ""
    return when (text) {
        "last-wins", "lastwins", "last-win" -> OCCUPANCY_LAST_WINS
        "exclusive", "occupy", "managed", "token" -> OCCUPANCY_EXCLUSIVE
        else -> DEFAULT_OCCUPANCY
    }
}

/** Return (canonical_state, busy) with 1.0 → 1.1 mapping (§9).
 *
 * Pass [busy]=null when the wire message omitted the field (use state defaults).
 */
fun normalizeDeviceState(state: Any?, busy: Boolean? = null): Pair<String, Boolean> {
    val raw = state?.toString()?.trim()?.lowercase().orEmpty().ifBlank { "online" }
    val busyGiven = busy != null
    val busyVal = busy ?: false
    return when (raw) {
        "registered" -> "online" to if (busyGiven) busyVal else false
        "managed", "ui" -> "online" to if (busyGiven) busyVal else true
        "offline" -> "offline" to false
        "online" -> "online" to busyVal
        else -> "online" to busyVal
    }
}

fun protoOk(value: String?): Boolean = value != null && value.startsWith(PROTO_PREFIX)

/** Parse `bmahs/<major>.<minor>` (or `bmahs/1`) into a version pair. */
fun protoVersion(value: String?): Pair<Int, Int>? {
    val text = value?.trim()?.lowercase() ?: return null
    if (!text.startsWith(PROTO_PREFIX)) return null
    val suffix = text.removePrefix(PROTO_PREFIX).trimStart('/', ' ')
    if (suffix.isEmpty()) return null
    val head = suffix.substringBefore('.')
    val tail = suffix.substringAfter('.', "")
    val major = head.toIntOrNull() ?: return null
    val minor = if (tail.isEmpty()) 0 else (tail.toIntOrNull() ?: return null)
    return major to minor
}

/** True when the peer control channel is JSON-RPC 2.0 (bmahs/1.2+). */
fun protoUsesJsonRpc(value: String?): Boolean {
    val (major, minor) = protoVersion(value) ?: return false
    return major > JSONRPC_MIN_MAJOR || (major == JSONRPC_MIN_MAJOR && minor >= JSONRPC_MIN_MINOR)
}

fun bmahsErrorCode(code: String): Int = BM_ERRORS[code]?.code ?: -32603

fun bmahsErrorRetryable(code: String): Boolean = BM_ERRORS[code]?.retryable ?: false

fun bmahsCodeForJsonRpc(code: Int): String? = JSONRPC_CODE_TO_BMAHS[code]

fun idOk(value: String?): Boolean =
    !value.isNullOrEmpty() && value.all { it.isLetterOrDigit() || it == '-' }

fun nowTs(): Long = System.currentTimeMillis() / 1000

/** No-heartbeat delete timeout: clamp(12 × hb, 60, 1800); missing hb → 60. */
fun staleAfterSec(hb: Double?): Double {
    var interval = hb ?: HB_DEFAULT_SEC
    if (interval <= 0) interval = HB_DEFAULT_SEC
    return maxOf(STALE_MIN_SEC, minOf(STALE_MAX_SEC, STALE_HB_MULT * interval))
}

fun staleAfterMs(hb: Double?): Long = (staleAfterSec(hb) * 1000).toLong()

fun wantMatches(want: String?, deviceType: String): Boolean {
    val parts = (want ?: "*").split(",").map { it.trim().lowercase() }.filter { it.isNotEmpty() }
    if (parts.isEmpty() || "*" in parts || "bmahs" in parts) return true
    return deviceType.lowercase() in parts
}
