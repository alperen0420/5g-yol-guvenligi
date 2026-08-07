package expo.modules.trafikyzfinal

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.net.wifi.WifiManager
import okhttp3.Dns
import okhttp3.ConnectionPool
import okhttp3.OkHttpClient
import java.net.InetAddress
import java.util.Locale
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference

private const val DEFAULT_CELLULAR_TIMEOUT_MS = 15_000L

/**
 * Keeps the final flow on the phone's default mobile-data SIM.
 *
 * Number Verification is completed inside WebView, so binding only an OkHttp
 * socket is not enough. The process is bound while the final flow is active;
 * native API clients are also given the same Network socket factory and DNS to
 * prevent a Wi-Fi handover in the middle of a request.
 */
class CellularNetworkManager(context: Context) {
  private data class Lease(
    val callback: ConnectivityManager.NetworkCallback,
    val network: Network
  )

  private val connectivityManager = context.applicationContext
    .getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
  private val wifiManager = context.applicationContext
    .getSystemService(Context.WIFI_SERVICE) as WifiManager
  private val acquireLock = Any()
  private val leaseLock = Any()

  @Volatile
  private var lease: Lease? = null

  fun acquireAndBind(timeoutMs: Long = DEFAULT_CELLULAR_TIMEOUT_MS): Map<String, Any?> {
    val network = acquireNetwork(timeoutMs)
    return describe(network, bound = true)
  }

  fun clientFor(
    baseClient: OkHttpClient,
    policy: String,
    timeoutMs: Long = DEFAULT_CELLULAR_TIMEOUT_MS
  ): OkHttpClient {
    return when (policy.trim().lowercase(Locale.ROOT).ifBlank { "default" }) {
      "default" -> baseClient
      "cellular-required" -> {
        val network = acquireNetwork(timeoutMs)
        baseClient.newBuilder()
          .connectionPool(ConnectionPool())
          .socketFactory(network.socketFactory)
          .dns(object : Dns {
            override fun lookup(hostname: String): List<InetAddress> =
              network.getAllByName(hostname).toList()
          })
          .build()
      }
      else -> throw FinalNativeException(
        "NETWORK_POLICY_INVALID",
        "Desteklenmeyen ağ politikası."
      )
    }
  }

  fun status(): Map<String, Any?> {
    val currentLease = synchronized(leaseLock) { lease }
    val boundNetwork = currentLease?.network?.takeIf(::isUsableCellular)
    val defaultNetwork = connectivityManager.activeNetwork
    val defaultCapabilities = connectivityManager.getNetworkCapabilities(defaultNetwork)
    val defaultTransport = when {
      defaultCapabilities?.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) == true -> "cellular"
      defaultCapabilities?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true -> "wifi"
      defaultCapabilities?.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) == true -> "ethernet"
      defaultNetwork == null -> "none"
      else -> "other"
    }
    return mapOf(
      "bound" to (boundNetwork != null),
      "cellularAvailable" to (boundNetwork != null || findExistingCellular() != null),
      "defaultTransport" to defaultTransport,
      "defaultValidated" to (
        defaultCapabilities?.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED) == true
      ),
      "transport" to if (boundNetwork != null) "cellular" else defaultTransport,
      "validated" to (boundNetwork != null),
      "wifiEnabled" to wifiManager.isWifiEnabled,
      "vpnActive" to connectivityManager.allNetworks.any { network ->
        connectivityManager.getNetworkCapabilities(network)
          ?.hasTransport(NetworkCapabilities.TRANSPORT_VPN) == true
      }
    )
  }

  fun release(): Map<String, Any?> {
    val previous = synchronized(leaseLock) {
      val value = lease
      lease = null
      value
    }
    connectivityManager.bindProcessToNetwork(null)
    previous?.callback?.let(::safeUnregister)
    return mapOf("bound" to false, "released" to (previous != null))
  }

  private fun acquireNetwork(timeoutMs: Long): Network {
    synchronized(acquireLock) {
      synchronized(leaseLock) { lease }
        ?.network
        ?.takeIf(::isUsableCellular)
        ?.let { existing ->
          if (!connectivityManager.bindProcessToNetwork(existing)) {
            throw FinalNativeException(
              "CELLULAR_BIND_FAILED",
              "Uygulama mobil veri hattına bağlanamadı."
            )
          }
          return existing
        }

      val stale = synchronized(leaseLock) {
        val value = lease
        lease = null
        value
      }
      stale?.callback?.let(::safeUnregister)

      val requestedNetwork = AtomicReference<Network?>(null)
      val ready = CountDownLatch(1)
      lateinit var callback: ConnectivityManager.NetworkCallback
      callback = object : ConnectivityManager.NetworkCallback() {
        private fun accept(network: Network) {
          if (!isUsableCellular(network)) return
          if (requestedNetwork.compareAndSet(null, network)) ready.countDown()
        }

        override fun onAvailable(network: Network) {
          accept(network)
        }

        override fun onCapabilitiesChanged(network: Network, capabilities: NetworkCapabilities) {
          if (
            capabilities.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) &&
            capabilities.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET) &&
            capabilities.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED)
          ) {
            if (requestedNetwork.compareAndSet(null, network)) ready.countDown()
          }
        }

        override fun onLost(network: Network) {
          val wasBound = synchronized(leaseLock) {
            if (lease?.callback === this && lease?.network == network) {
              lease = null
              true
            } else {
              false
            }
          }
          if (wasBound) connectivityManager.bindProcessToNetwork(null)
        }

        override fun onUnavailable() {
          ready.countDown()
        }
      }

      val request = NetworkRequest.Builder()
        .addTransportType(NetworkCapabilities.TRANSPORT_CELLULAR)
        .addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
        .build()

      try {
        connectivityManager.requestNetwork(request, callback)
      } catch (error: SecurityException) {
        throw FinalNativeException(
          "CELLULAR_PERMISSION_MISSING",
          "Android mobil ağ izni kullanılamıyor.",
          error
        )
      } catch (error: Exception) {
        throw FinalNativeException(
          "CELLULAR_REQUEST_FAILED",
          "Mobil veri ağı istenemedi.",
          error
        )
      }

      val waitMs = timeoutMs.coerceIn(5_000L, 30_000L)
      val signalled = try {
        ready.await(waitMs, TimeUnit.MILLISECONDS)
      } catch (error: InterruptedException) {
        Thread.currentThread().interrupt()
        safeUnregister(callback)
        throw FinalNativeException(
          "CELLULAR_REQUEST_INTERRUPTED",
          "Mobil veri bağlantısı beklenirken işlem kesildi.",
          error
        )
      }

      val network = requestedNetwork.get()
      if (!signalled || network == null || !isUsableCellular(network)) {
        safeUnregister(callback)
        throw FinalNativeException(
          "CELLULAR_NETWORK_UNAVAILABLE",
          "Mobil veri ağı bulunamadı. Galaxy S25'te SIM'i varsayılan mobil veri hattı seçin; mobil veriyi açıp Wi-Fi/VPN'i kapatın."
        )
      }
      if (!connectivityManager.bindProcessToNetwork(network)) {
        safeUnregister(callback)
        throw FinalNativeException(
          "CELLULAR_BIND_FAILED",
          "Uygulama mobil veri hattına bağlanamadı."
        )
      }

      synchronized(leaseLock) { lease = Lease(callback, network) }
      return network
    }
  }

  private fun findExistingCellular(): Network? = connectivityManager.allNetworks.firstOrNull(::isUsableCellular)

  private fun isUsableCellular(network: Network): Boolean {
    val capabilities = connectivityManager.getNetworkCapabilities(network) ?: return false
    return capabilities.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) &&
      capabilities.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET) &&
      capabilities.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED)
  }

  private fun describe(network: Network, bound: Boolean): Map<String, Any?> {
    val capabilities = connectivityManager.getNetworkCapabilities(network)
    return mapOf(
      "bound" to bound,
      "cellularAvailable" to true,
      "metered" to (capabilities?.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_METERED) != true),
      "transport" to "cellular",
      "validated" to (capabilities?.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED) == true)
    )
  }

  private fun safeUnregister(callback: ConnectivityManager.NetworkCallback) {
    try {
      connectivityManager.unregisterNetworkCallback(callback)
    } catch (_: IllegalArgumentException) {
      // Callback was already unregistered by Android.
    }
  }
}
