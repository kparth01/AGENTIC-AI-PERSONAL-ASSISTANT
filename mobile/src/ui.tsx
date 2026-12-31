// Shared pieces in the web app's style: the JARVIS wordmark, page header, buttons, cards.
import type React from 'react';
import { ActivityIndicator, Pressable, StyleSheet, Text, View, type ViewStyle } from 'react-native';
import { BRAND, MONO, RADIUS } from './theme';

export function Logo({ compact = false }: { compact?: boolean }) {
  return (
    <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8 }}>
      <View style={styles.badge}><Text style={styles.badgeText}>✦</Text></View>
      {!compact && <Text style={styles.wordmark}>JARVIS</Text>}
    </View>
  );
}

export function Header({ title, left, right }: { title?: string; left?: React.ReactNode; right?: React.ReactNode }) {
  return (
    <View style={styles.header}>
      <View style={styles.side}>{left}</View>
      <View style={{ flex: 1, alignItems: 'center' }}>
        {title ? <Text style={styles.title} numberOfLines={1}>{title}</Text> : <Logo />}
      </View>
      <View style={[styles.side, { alignItems: 'flex-end' }]}>{right}</View>
    </View>
  );
}

export function Button({ label, onPress, kind = 'primary', disabled, busy, style }: {
  label: string; onPress: () => void; kind?: 'primary' | 'soft' | 'danger'; disabled?: boolean; busy?: boolean; style?: ViewStyle;
}) {
  const bg = kind === 'primary' ? BRAND.blue : kind === 'danger' ? '#fdecea' : BRAND.softButton;
  const fg = kind === 'primary' ? BRAND.white : kind === 'danger' ? BRAND.error : BRAND.blueDark;
  return (
    <Pressable accessibilityRole="button" onPress={onPress} disabled={disabled || busy}
      style={({ pressed }) => [styles.button, { backgroundColor: bg, opacity: disabled ? 0.5 : pressed ? 0.8 : 1 }, style]}>
      {busy ? <ActivityIndicator color={fg} /> : <Text style={[styles.buttonText, { color: fg }]}>{label}</Text>}
    </Pressable>
  );
}

export function IconButton({ label, glyph, onPress, disabled }: { label: string; glyph: string; onPress: () => void; disabled?: boolean }) {
  return (
    <Pressable accessibilityRole="button" accessibilityLabel={label} onPress={onPress} disabled={disabled} hitSlop={8}
      style={({ pressed }) => [styles.icon, { opacity: disabled ? 0.4 : pressed ? 0.6 : 1 }]}>
      <Text style={styles.iconText}>{glyph}</Text>
    </Pressable>
  );
}

export function Card({ title, children }: { title?: string; children: React.ReactNode }) {
  return (
    <View style={styles.card}>
      {title ? <Text style={styles.cardTitle}>{title}</Text> : null}
      {children}
    </View>
  );
}

export function Notice({ text, kind = 'error', onClose }: { text: string; kind?: 'error' | 'warning' | 'info'; onClose?: () => void }) {
  const colors = { error: ['#fdecea', BRAND.error], warning: ['#fff4e5', '#8a5300'], info: [BRAND.sidebar, BRAND.blueDark] }[kind];
  return (
    <Pressable onPress={onClose} style={[styles.notice, { backgroundColor: colors[0] }]}>
      <Text style={{ color: colors[1], fontSize: 14 }}>{text}</Text>
    </Pressable>
  );
}

export const styles = StyleSheet.create({
  badge: { width: 30, height: 30, borderRadius: 9, backgroundColor: BRAND.blue, alignItems: 'center', justifyContent: 'center',
           shadowColor: BRAND.blue, shadowOpacity: 0.35, shadowRadius: 4, shadowOffset: { width: 0, height: 2 } },
  badgeText: { color: BRAND.white, fontSize: 16 },
  wordmark: { fontFamily: MONO, fontWeight: '700', letterSpacing: 5, fontSize: 18, color: BRAND.blueDark },
  header: { flexDirection: 'row', alignItems: 'center', paddingHorizontal: 12, height: 52, borderBottomWidth: 1,
            borderBottomColor: BRAND.border, backgroundColor: BRAND.white },
  side: { width: 72 },
  title: { fontSize: 17, fontWeight: '600', color: BRAND.text },
  button: { borderRadius: RADIUS, paddingVertical: 12, paddingHorizontal: 16, alignItems: 'center', justifyContent: 'center' },
  buttonText: { fontSize: 15, fontWeight: '600' },
  icon: { paddingHorizontal: 6, paddingVertical: 4 },
  iconText: { fontSize: 22, color: BRAND.blueDark },
  card: { backgroundColor: BRAND.white, borderRadius: 14, borderWidth: 1, borderColor: BRAND.border, padding: 14, marginBottom: 14 },
  cardTitle: { fontSize: 15, fontWeight: '600', color: BRAND.text, marginBottom: 8 },
  notice: { borderRadius: RADIUS, padding: 12, marginBottom: 12 },
});
