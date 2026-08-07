import { useEffect, useRef } from 'react';
import { Animated, Easing, StyleSheet, Text, View } from 'react-native';

import { theme } from '../theme';

export type TransitionDestination = 'flow' | 'result' | 'traces';

type LoadingOverlayProps = {
  destination?: TransitionDestination;
  visible: boolean;
};

const CONTENT: Record<TransitionDestination, { eyebrow: string; title: string; copy: string }> = {
  flow: {
    eyebrow: 'CANLI AKIŞ',
    title: 'Akış eşitleniyor',
    copy: 'Kayıt durumu güvenle geri yükleniyor',
  },
  result: {
    eyebrow: 'AI SONUCU',
    title: 'Sonuç hazırlanıyor',
    copy: 'Analiz verileri son durumuyla eşitleniyor',
  },
  traces: {
    eyebrow: 'SİSTEM İZLERİ',
    title: 'İzler getiriliyor',
    copy: 'Uçtan uca olay kayıtları eşitleniyor',
  },
};

export function LoadingOverlay({ destination = 'flow', visible }: LoadingOverlayProps) {
  const progress = useRef(new Animated.Value(0)).current;

  useEffect(() => {
    if (!visible) return undefined;

    progress.setValue(0);
    const animation = Animated.loop(
      Animated.timing(progress, {
        duration: 1450,
        easing: Easing.inOut(Easing.cubic),
        toValue: 1,
        useNativeDriver: true,
      }),
    );
    animation.start();
    return () => animation.stop();
  }, [progress, visible]);

  if (!visible) return null;

  const content = CONTENT[destination];
  const signalTranslateY = progress.interpolate({
    inputRange: [0, 1],
    outputRange: [58, -62],
  });
  const signalOpacity = progress.interpolate({
    inputRange: [0, 0.12, 0.84, 1],
    outputRange: [0, 1, 1, 0],
  });
  const signalScale = progress.interpolate({
    inputRange: [0, 0.5, 1],
    outputRange: [0.82, 1.08, 0.82],
  });
  const scanTranslateY = progress.interpolate({
    inputRange: [0, 1],
    outputRange: [-58, 70],
  });
  const scanOpacity = progress.interpolate({
    inputRange: [0, 0.22, 0.78, 1],
    outputRange: [0, 0.42, 0.42, 0],
  });

  return (
    <View
      style={styles.overlay}
      accessibilityLiveRegion="polite"
      accessibilityRole="progressbar"
      accessibilityLabel={`${content.title}. ${content.copy}.`}
      accessibilityViewIsModal
    >
      <View style={styles.ambientRingLarge} />
      <View style={styles.ambientRingSmall} />

      <View style={styles.brandRow}>
        <View style={styles.brandMark}>
          <View style={styles.brandMarkLine} />
          <View style={styles.brandMarkPoint} />
        </View>
        <Text style={styles.brandName}>TRAFİK YZ</Text>
      </View>

      <View style={styles.visualCard}>
        <View style={styles.visualHeader}>
          <Text style={styles.visualLabel}>ROUTE / DATA</Text>
          <View style={styles.liveBadge}>
            <View style={styles.liveDot} />
            <Text style={styles.liveText}>SYNC</Text>
          </View>
        </View>

        <View style={styles.routeField}>
          <View style={styles.horizon} />
          <View style={[styles.roadEdge, styles.roadEdgeLeft]} />
          <View style={[styles.roadEdge, styles.roadEdgeRight]} />
          <View style={[styles.laneDash, styles.laneDashOne]} />
          <View style={[styles.laneDash, styles.laneDashTwo]} />
          <View style={[styles.laneDash, styles.laneDashThree]} />
          <View style={[styles.routeNode, styles.routeNodeOne]} />
          <View style={[styles.routeNode, styles.routeNodeTwo]} />
          <View style={[styles.routeNode, styles.routeNodeThree]} />

          <Animated.View
            style={[
              styles.scanLine,
              { opacity: scanOpacity, transform: [{ translateY: scanTranslateY }] },
            ]}
          />

          <Animated.View
            style={[
              styles.signal,
              {
                opacity: signalOpacity,
                transform: [{ translateY: signalTranslateY }, { scale: signalScale }, { rotate: '45deg' }],
              },
            ]}
          >
            <View style={styles.signalCore} />
          </Animated.View>
        </View>

        <View style={styles.visualFooter}>
          <Text style={styles.endpoint}>DEVICE</Text>
          <View style={styles.footerLine} />
          <Text style={styles.endpoint}>EDGE</Text>
          <View style={styles.footerLine} />
          <Text style={styles.endpoint}>AI</Text>
        </View>
      </View>

      <View style={styles.copyBlock}>
        <Text style={styles.eyebrow}>{content.eyebrow}</Text>
        <Text style={styles.title}>{content.title}</Text>
        <Text style={styles.copy}>{content.copy}</Text>
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  overlay: {
    alignItems: 'center',
    backgroundColor: theme.colors.background,
    bottom: 0,
    justifyContent: 'center',
    left: 0,
    overflow: 'hidden',
    paddingHorizontal: 28,
    position: 'absolute',
    right: 0,
    top: 0,
    zIndex: 10,
  },
  ambientRingLarge: {
    borderColor: 'rgba(216, 86, 47, 0.07)',
    borderRadius: 240,
    borderWidth: 1,
    height: 480,
    position: 'absolute',
    width: 480,
  },
  ambientRingSmall: {
    borderColor: 'rgba(23, 26, 24, 0.05)',
    borderRadius: 168,
    borderWidth: 1,
    height: 336,
    position: 'absolute',
    width: 336,
  },
  brandRow: {
    alignItems: 'center',
    flexDirection: 'row',
    marginBottom: 20,
  },
  brandMark: {
    alignItems: 'center',
    backgroundColor: theme.colors.ink,
    borderRadius: 8,
    height: 30,
    justifyContent: 'center',
    marginRight: 10,
    overflow: 'hidden',
    position: 'relative',
    width: 30,
  },
  brandMarkLine: {
    backgroundColor: '#FFFFFF',
    height: 1,
    transform: [{ rotate: '-32deg' }],
    width: 15,
  },
  brandMarkPoint: {
    backgroundColor: theme.colors.primary,
    borderRadius: 3,
    height: 6,
    position: 'absolute',
    right: 6,
    top: 7,
    width: 6,
  },
  brandName: {
    color: theme.colors.ink,
    fontSize: 13,
    fontWeight: '800',
    letterSpacing: 2.1,
  },
  visualCard: {
    backgroundColor: theme.colors.ink,
    borderRadius: 18,
    height: 238,
    overflow: 'hidden',
    paddingHorizontal: 18,
    paddingVertical: 16,
    width: 224,
  },
  visualHeader: {
    alignItems: 'center',
    flexDirection: 'row',
    justifyContent: 'space-between',
  },
  visualLabel: {
    color: 'rgba(255, 255, 255, 0.52)',
    fontSize: 9,
    fontWeight: '700',
    letterSpacing: 1.4,
  },
  liveBadge: {
    alignItems: 'center',
    flexDirection: 'row',
  },
  liveDot: {
    backgroundColor: theme.colors.primary,
    borderRadius: 3,
    height: 6,
    marginRight: 6,
    width: 6,
  },
  liveText: {
    color: 'rgba(255, 255, 255, 0.72)',
    fontSize: 9,
    fontWeight: '800',
    letterSpacing: 1.1,
  },
  routeField: {
    flex: 1,
    marginVertical: 9,
    overflow: 'hidden',
    position: 'relative',
  },
  horizon: {
    backgroundColor: 'rgba(255, 255, 255, 0.12)',
    height: 1,
    left: 10,
    position: 'absolute',
    right: 10,
    top: 25,
  },
  roadEdge: {
    backgroundColor: 'rgba(255, 255, 255, 0.18)',
    height: 172,
    position: 'absolute',
    top: 4,
    width: 1,
  },
  roadEdgeLeft: {
    left: 49,
    transform: [{ rotate: '17deg' }],
  },
  roadEdgeRight: {
    right: 49,
    transform: [{ rotate: '-17deg' }],
  },
  laneDash: {
    backgroundColor: 'rgba(255, 255, 255, 0.34)',
    height: 17,
    left: '50%',
    marginLeft: -1,
    position: 'absolute',
    width: 2,
  },
  laneDashOne: { top: 27 },
  laneDashTwo: { top: 67 },
  laneDashThree: { top: 113 },
  routeNode: {
    backgroundColor: theme.colors.ink,
    borderColor: 'rgba(255, 255, 255, 0.42)',
    borderRadius: 4,
    borderWidth: 1,
    height: 8,
    position: 'absolute',
    width: 8,
  },
  routeNodeOne: { left: 34, top: 39 },
  routeNodeTwo: { right: 26, top: 83 },
  routeNodeThree: { left: 24, top: 123 },
  scanLine: {
    backgroundColor: theme.colors.primary,
    height: 1,
    left: 18,
    position: 'absolute',
    right: 18,
    top: '50%',
  },
  signal: {
    alignItems: 'center',
    backgroundColor: theme.colors.primary,
    borderRadius: 6,
    height: 26,
    justifyContent: 'center',
    left: '50%',
    marginLeft: -13,
    marginTop: -13,
    position: 'absolute',
    top: '50%',
    width: 26,
  },
  signalCore: {
    borderColor: '#FFFFFF',
    borderRadius: 2,
    borderWidth: 1.5,
    height: 9,
    width: 9,
  },
  visualFooter: {
    alignItems: 'center',
    flexDirection: 'row',
  },
  endpoint: {
    color: 'rgba(255, 255, 255, 0.48)',
    fontSize: 8,
    fontWeight: '800',
    letterSpacing: 1,
  },
  footerLine: {
    backgroundColor: 'rgba(255, 255, 255, 0.14)',
    flex: 1,
    height: 1,
    marginHorizontal: 9,
  },
  copyBlock: {
    alignItems: 'center',
    marginTop: 25,
  },
  eyebrow: {
    color: theme.colors.primary,
    fontSize: 10,
    fontWeight: '800',
    letterSpacing: 1.7,
    marginBottom: 8,
  },
  title: {
    color: theme.colors.ink,
    fontSize: 23,
    fontWeight: '800',
    letterSpacing: -0.45,
  },
  copy: {
    color: theme.colors.muted,
    fontSize: 14,
    lineHeight: 20,
    marginTop: 7,
    textAlign: 'center',
  },
});
