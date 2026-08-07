import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { theme } from '../theme';

type ConnectionErrorProps = {
  message: string;
  appUrl: string;
  onRetry: () => void;
};

const HELP_STEPS = [
  'Canlı SIM/API modunda varsayılan veri SIM’ini ve mobil veriyi kontrol et.',
  'Canlı moddaysa final backend adresinin cihazdan erişilebilir olduğunu doğrula.',
  'Bağlantı düzeldikten sonra uygulama içeriğini yeniden yükle.',
];

export function ConnectionError({ message, appUrl, onRetry }: ConnectionErrorProps) {
  return (
    <SafeAreaView style={styles.safeArea}>
      <ScrollView contentContainerStyle={styles.content}>
        <View style={styles.iconBox}>
          <Text style={styles.icon}>!</Text>
        </View>
        <Text style={styles.eyebrow}>BAĞLANTI DURUMU</Text>
        <Text style={styles.title}>Uygulama içeriği açılamadı</Text>
        <Text style={styles.copy}>{message}</Text>

        <View style={styles.urlCard}>
          <Text style={styles.urlLabel}>Bağlantı adresi</Text>
          <Text selectable style={styles.urlValue}>
            {appUrl}
          </Text>
        </View>

        <View style={styles.stepsCard}>
          {HELP_STEPS.map((step, index) => (
            <View key={step} style={styles.stepRow}>
              <View style={styles.stepNumber}>
                <Text style={styles.stepNumberText}>{index + 1}</Text>
              </View>
              <Text style={styles.stepText}>{step}</Text>
            </View>
          ))}
        </View>

        <Pressable
          accessibilityRole="button"
          accessibilityLabel="Bağlantıyı yeniden dene"
          onPress={onRetry}
          style={({ pressed }) => [styles.retryButton, pressed && styles.retryButtonPressed]}
        >
          <Text style={styles.retryButtonText}>Yeniden dene</Text>
        </Pressable>
      </ScrollView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safeArea: {
    backgroundColor: theme.colors.background,
    flex: 1,
  },
  content: {
    flexGrow: 1,
    justifyContent: 'center',
    paddingHorizontal: 24,
    paddingVertical: 32,
  },
  iconBox: {
    alignItems: 'center',
    backgroundColor: '#FEECEB',
    borderRadius: 8,
    height: 52,
    justifyContent: 'center',
    marginBottom: 24,
    width: 52,
  },
  icon: {
    color: theme.colors.danger,
    fontSize: 26,
    fontWeight: '800',
  },
  eyebrow: {
    color: theme.colors.primary,
    fontSize: 12,
    fontWeight: '800',
    letterSpacing: 1.3,
  },
  title: {
    color: theme.colors.ink,
    fontSize: 28,
    fontWeight: '800',
    letterSpacing: -0.7,
    lineHeight: 34,
    marginTop: 8,
  },
  copy: {
    color: theme.colors.muted,
    fontSize: 15,
    lineHeight: 22,
    marginTop: 12,
  },
  urlCard: {
    backgroundColor: theme.colors.surface,
    borderColor: theme.colors.border,
    borderRadius: theme.radius.medium,
    borderWidth: 1,
    marginTop: 24,
    padding: 16,
  },
  urlLabel: {
    color: theme.colors.muted,
    fontSize: 12,
    fontWeight: '600',
  },
  urlValue: {
    color: theme.colors.ink,
    fontFamily: 'Courier',
    fontSize: 12,
    lineHeight: 18,
    marginTop: 6,
  },
  stepsCard: {
    gap: 14,
    marginTop: 24,
  },
  stepRow: {
    alignItems: 'center',
    flexDirection: 'row',
    gap: 12,
  },
  stepNumber: {
    alignItems: 'center',
    backgroundColor: theme.colors.primarySoft,
    borderRadius: 6,
    height: 28,
    justifyContent: 'center',
    width: 28,
  },
  stepNumberText: {
    color: theme.colors.primary,
    fontSize: 12,
    fontWeight: '800',
  },
  stepText: {
    color: theme.colors.ink,
    flex: 1,
    fontSize: 14,
    lineHeight: 20,
  },
  retryButton: {
    alignItems: 'center',
    backgroundColor: theme.colors.primary,
    borderRadius: theme.radius.medium,
    marginTop: 30,
    paddingHorizontal: 20,
    paddingVertical: 16,
  },
  retryButtonPressed: {
    opacity: 0.82,
  },
  retryButtonText: {
    color: '#FFFFFF',
    fontSize: 15,
    fontWeight: '800',
  },
});
