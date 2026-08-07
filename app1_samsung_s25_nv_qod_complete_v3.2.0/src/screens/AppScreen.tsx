import { useEffect, useMemo, useRef, useState } from 'react';
import { StatusBar } from 'expo-status-bar';
import { StyleSheet, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { WebView, type WebViewMessageEvent } from 'react-native-webview';
import {
  addFinalNativeProgressListener,
  executeFinalNativeCommand,
  type FinalNativeProgressEvent,
} from 'trafik-yz-final';

import { ConnectionError } from '../components/ConnectionError';
import { LoadingOverlay, type TransitionDestination } from '../components/LoadingOverlay';
import { resolveAppUrl } from '../app-url';
import { getNativeRuntimeConfig } from '../runtime-config';
import { theme } from '../theme';

const runtimeConfig = JSON.stringify(getNativeRuntimeConfig()).replace(/</g, '\\u003c');
function createAppBootstrap(insets: { bottom: number; left: number; right: number; top: number }) {
  const nativeInsets = JSON.stringify({
    bottom: Math.ceil(insets.bottom),
    left: Math.ceil(insets.left),
    right: Math.ceil(insets.right),
    top: Math.ceil(insets.top),
  });
  return `
  (() => {
    window.__TRAFIK_YZ_NATIVE_CONFIG__ = ${runtimeConfig};
    document.documentElement.dataset.nativeShell = 'true';
    document.documentElement.style.touchAction = 'pan-x pan-y';
    const nativeInsets = ${nativeInsets};
    Object.entries(nativeInsets).forEach(([edge, value]) => {
      document.documentElement.style.setProperty('--native-safe-' + edge, value + 'px');
    });

    const postAppMessage = (payload) => {
      if (!window.ReactNativeWebView?.postMessage) return;
      window.ReactNativeWebView.postMessage(JSON.stringify({
        protocol: 'trafik-yz-app-shell-v1',
        ...payload,
      }));
    };

    const connectSystemBarObserver = () => {
      const authOverlay = document.getElementById('authOverlay');
      const sync = () => {
        const authVisible = Boolean(
          authOverlay
          && !authOverlay.hidden
          && !authOverlay.classList.contains('hidden')
          && getComputedStyle(authOverlay).visibility !== 'hidden'
        );
        postAppMessage({ type: 'system-bars', contentStyle: authVisible ? 'light' : 'dark' });
      };
      sync();
      if (authOverlay) {
        new MutationObserver(sync).observe(authOverlay, {
          attributes: true,
          attributeFilter: ['class', 'hidden', 'style'],
        });
      }
    };

    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', connectSystemBarObserver, { once: true });
    } else {
      connectSystemBarObserver();
    }

    document.addEventListener('click', (event) => {
      const anchor = event.target?.closest?.('a[href]');
      if (!anchor || anchor.target === '_blank' || anchor.hasAttribute('download')) return;
      try {
        const target = new URL(anchor.href, window.location.href);
        if (target.origin !== window.location.origin || !/\\.html$/.test(target.pathname)) return;
        postAppMessage({ type: 'navigation-start', target: target.pathname.split('/').pop() });
      } catch (_error) {
        // Geçersiz veya uygulama dışı bağlantıları WebView'in normal akışına bırak.
      }
    }, true);

    const preventGesture = (event) => event.preventDefault();
    document.addEventListener('gesturestart', preventGesture, { passive: false });
    document.addEventListener('gesturechange', preventGesture, { passive: false });
    document.addEventListener('gestureend', preventGesture, { passive: false });
    document.addEventListener('touchmove', (event) => {
      if (event.touches?.length > 1) event.preventDefault();
    }, { passive: false });
  })();
  true;
`;
}

const MIN_TRANSITION_MS = 680;
const READY_FALLBACK_MS = 1800;
const MAX_TRANSITION_MS = 8000;

function destinationFromTarget(target?: string): TransitionDestination {
  const normalized = String(target || '').toLowerCase();
  if (normalized.includes('history')) return 'result';
  if (normalized.includes('settings')) return 'traces';
  return 'flow';
}

export function AppScreen() {
  const insets = useSafeAreaInsets();
  const webViewRef = useRef<WebView>(null);
  const [appUrl, setAppUrl] = useState<string | null>(null);
  const [bootstrapKey, setBootstrapKey] = useState(0);
  const [reloadKey, setReloadKey] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [transitionVisible, setTransitionVisible] = useState(true);
  const [transitionDestination, setTransitionDestination] = useState<TransitionDestination>('flow');
  const [statusBarStyle, setStatusBarStyle] = useState<'dark' | 'light'>('dark');
  const appBootstrap = useMemo(
    () => createAppBootstrap(insets),
    [insets.bottom, insets.left, insets.right, insets.top],
  );
  const transitionVisibleRef = useRef(true);
  const transitionStartedAtRef = useRef(Date.now());
  const hideTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const fallbackTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  function clearTimer(timerRef: typeof hideTimerRef) {
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = null;
  }

  function hideTransitionNow() {
    clearTimer(hideTimerRef);
    clearTimer(fallbackTimerRef);
    transitionVisibleRef.current = false;
    setTransitionVisible(false);
  }

  function showTransition(target?: string) {
    clearTimer(hideTimerRef);
    clearTimer(fallbackTimerRef);
    if (!transitionVisibleRef.current) transitionStartedAtRef.current = Date.now();
    transitionVisibleRef.current = true;
    setTransitionDestination(destinationFromTarget(target));
    setTransitionVisible(true);
    fallbackTimerRef.current = setTimeout(hideTransitionNow, MAX_TRANSITION_MS);
  }

  function completeTransition() {
    clearTimer(fallbackTimerRef);
    const elapsed = Date.now() - transitionStartedAtRef.current;
    const remaining = Math.max(0, MIN_TRANSITION_MS - elapsed);
    clearTimer(hideTimerRef);
    hideTimerRef.current = setTimeout(hideTransitionNow, remaining);
  }

  function scheduleLoadFallback() {
    clearTimer(fallbackTimerRef);
    fallbackTimerRef.current = setTimeout(completeTransition, READY_FALLBACK_MS);
  }

  useEffect(() => {
    let active = true;
    setError(null);
    resolveAppUrl()
      .then((url) => {
        if (active) setAppUrl(url);
      })
      .catch((reason) => {
        if (active) setError(reason?.message || 'Uygulama içeriği hazırlanamadı.');
      });
    return () => {
      active = false;
    };
  }, [bootstrapKey]);

  useEffect(() => {
    fallbackTimerRef.current = setTimeout(hideTransitionNow, MAX_TRANSITION_MS);
    return () => {
      clearTimer(hideTimerRef);
      clearTimer(fallbackTimerRef);
    };
  }, []);

  useEffect(() => {
    const subscription = addFinalNativeProgressListener((event: FinalNativeProgressEvent) => {
      postNativeResponse({
        protocol: 'trafik-yz-native-v1',
        requestId: event.requestId,
        status: 'progress',
        progress: event.progress,
        payload: event.payload || {},
      });
    });
    return () => subscription?.remove();
  }, []);

  function retry() {
    setError(null);
    transitionStartedAtRef.current = Date.now();
    showTransition('home.html');
    if (appUrl) {
      setReloadKey((current) => current + 1);
    } else {
      setBootstrapKey((current) => current + 1);
    }
  }

  function postNativeResponse(message: Record<string, unknown>) {
    const serialized = JSON.stringify(message);
    webViewRef.current?.injectJavaScript(
      `window.__TRAFIK_YZ_NATIVE_RECEIVE__(${JSON.stringify(serialized)}); true;`,
    );
  }

  async function handleNativeRequest(request: {
    command?: string;
    payload?: Record<string, unknown>;
    requestId: string;
  }) {
    try {
      const payload = await executeFinalNativeCommand(
        String(request.command || ''),
        request.payload || {},
        request.requestId,
      );
      postNativeResponse({
        protocol: 'trafik-yz-native-v1',
        requestId: request.requestId,
        status: 'success',
        payload,
      });
    } catch (reason) {
      const nativeError = reason as { code?: string; message?: string };
      postNativeResponse({
        protocol: 'trafik-yz-native-v1',
        requestId: request.requestId,
        status: 'error',
        code: nativeError.code || 'NATIVE_OPERATION_FAILED',
        message: nativeError.message || 'Native işlem tamamlanamadı.',
      });
    }
  }

  function handleWebViewMessage(event: WebViewMessageEvent) {
    if (!isInternalAppUrl(event.nativeEvent.url)) return;
    let request: {
      protocol?: string;
      requestId?: string;
      command?: string;
      payload?: Record<string, unknown>;
      target?: string;
      type?: string;
      contentStyle?: string;
    };
    try {
      request = JSON.parse(event.nativeEvent.data);
    } catch {
      return;
    }

    if (request.protocol === 'trafik-yz-app-shell-v1') {
      if (request.type === 'navigation-start') showTransition(request.target);
      if (request.type === 'route-ready') completeTransition();
      if (request.type === 'system-bars') {
        setStatusBarStyle(request.contentStyle === 'light' ? 'light' : 'dark');
      }
      return;
    }

    if (request.protocol !== 'trafik-yz-native-v1' || !request.requestId) return;
    void handleNativeRequest({
      command: request.command,
      payload: request.payload,
      requestId: request.requestId,
    });
  }

  function isInternalAppUrl(url: string): boolean {
    if (!appUrl) return false;
    try {
      const current = new URL(appUrl);
      const target = new URL(url);
      return current.origin === target.origin && /\.html$/.test(target.pathname);
    } catch {
      return false;
    }
  }

  function handleAuthCallback(url: string): boolean {
    if (!url.toLowerCase().startsWith('trafikyz://auth/callback') || !appUrl) return false;
    const incomingUrl = new URL(url);
    const callbackUrl = new URL(appUrl);
    callbackUrl.searchParams.set('auth', 'callback');
    ['ticket', 'reason', 'verified'].forEach((key) => {
      const value = incomingUrl.searchParams.get(key);
      if (value) callbackUrl.searchParams.set(key, value);
    });
    showTransition('home.html');
    setTimeout(() => {
      webViewRef.current?.injectJavaScript(
        `window.location.replace(${JSON.stringify(callbackUrl.toString())}); true;`,
      );
    }, 0);
    return true;
  }

  if (error) {
    return (
      <>
        <StatusBar style="dark" animated backgroundColor="transparent" translucent />
        <ConnectionError message={error} appUrl={appUrl || 'Android uygulama içeriği'} onRetry={retry} />
      </>
    );
  }

  if (!appUrl) {
    return (
      <>
        <StatusBar style="dark" animated backgroundColor="transparent" translucent />
        <View style={styles.container}>
          <LoadingOverlay visible destination="flow" />
        </View>
      </>
    );
  }

  return (
    <>
      <StatusBar style={statusBarStyle} animated backgroundColor="transparent" translucent />
      <View style={styles.container}>
        <WebView
        ref={webViewRef}
        key={reloadKey}
        source={{ uri: appUrl }}
        style={styles.webView}
        originWhitelist={['http://*', 'https://*']}
        javaScriptEnabled
        domStorageEnabled
        allowsInlineMediaPlayback
        allowsFullscreenVideo
        mediaPlaybackRequiresUserAction={false}
        allowsBackForwardNavigationGestures={false}
        setBuiltInZoomControls={false}
        setDisplayZoomControls={false}
        pullToRefreshEnabled
        setSupportMultipleWindows={false}
        cacheEnabled
        sharedCookiesEnabled
        thirdPartyCookiesEnabled
        allowFileAccess
        allowFileAccessFromFileURLs
        allowUniversalAccessFromFileURLs
        contentInsetAdjustmentBehavior="never"
        automaticallyAdjustContentInsets={false}
        injectedJavaScriptBeforeContentLoaded={appBootstrap}
        onMessage={handleWebViewMessage}
        onShouldStartLoadWithRequest={(request) => !handleAuthCallback(request.url)}
        onLoadStart={(event) => {
          if (isInternalAppUrl(event.nativeEvent.url)) showTransition(event.nativeEvent.url);
          else hideTransitionNow();
        }}
        onLoadEnd={scheduleLoadFallback}
        onError={(event) => {
          hideTransitionNow();
          setError(event.nativeEvent.description || 'Yerel HTTP bağlantısı kurulamadı.');
        }}
        onHttpError={(event) => {
          hideTransitionNow();
          setError(`Uygulama sunucusu HTTP ${event.nativeEvent.statusCode} yanıtı verdi.`);
        }}
        onContentProcessDidTerminate={retry}
        />
        <LoadingOverlay visible={transitionVisible} destination={transitionDestination} />
      </View>
    </>
  );
}

const styles = StyleSheet.create({
  container: {
    backgroundColor: theme.colors.background,
    flex: 1,
  },
  webView: {
    backgroundColor: theme.colors.background,
    flex: 1,
  },
});
