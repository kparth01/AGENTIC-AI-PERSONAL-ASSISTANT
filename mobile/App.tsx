import { useEffect, useState } from 'react';
import { ActivityIndicator, Pressable, StyleSheet, Text, View } from 'react-native';
import { SafeAreaProvider, SafeAreaView } from 'react-native-safe-area-context';
import { StatusBar } from 'expo-status-bar';
import { api, clearCredentials, loadCredentials } from './src/api';
import { BRAND } from './src/theme';
import LoginScreen from './src/screens/LoginScreen';
import ChatsScreen from './src/screens/ChatsScreen';
import ChatScreen from './src/screens/ChatScreen';
import DocumentsScreen from './src/screens/DocumentsScreen';
import SchedulesScreen from './src/screens/SchedulesScreen';
import SettingsScreen from './src/screens/SettingsScreen';

type Tab = 'chats' | 'documents' | 'scheduled' | 'settings';
const TABS: { id: Tab; label: string; glyph: string }[] = [
  { id: 'chats', label: 'Chats', glyph: '💬' },
  { id: 'documents', label: 'Documents', glyph: '📄' },
  { id: 'scheduled', label: 'Scheduled', glyph: '⏰' },
  { id: 'settings', label: 'Settings', glyph: '⚙︎' },
];

export default function App() {
  const [state, setState] = useState<'loading' | 'signedOut' | 'signedIn'>('loading');
  const [tab, setTab] = useState<Tab>('chats');
  const [openChat, setOpenChat] = useState<{ id: string | null } | null>(null);
  const [owner, setOwner] = useState('');
  const [refreshKey, setRefreshKey] = useState(0);

  useEffect(() => { loadCredentials().then((ok) => setState(ok ? 'signedIn' : 'signedOut')); }, []);
  useEffect(() => {
    if (state === 'signedIn') api<{ owner: string }>('GET', '/status').then((r) => setOwner(r.owner || '')).catch(() => undefined);
  }, [state]);

  const signOut = async () => { await clearCredentials(); setOpenChat(null); setState('signedOut'); };
  const showChat = (id: string | null) => setOpenChat({ id });
  const closeChat = () => { setOpenChat(null); setRefreshKey((n) => n + 1); };

  let body;
  if (state === 'loading') body = <View style={st.center}><ActivityIndicator color={BRAND.blue} /></View>;
  else if (state === 'signedOut') body = <LoginScreen onSignedIn={() => setState('signedIn')} />;
  else if (openChat) body = <ChatScreen key={openChat.id || 'new'} sessionId={openChat.id} onBack={closeChat} ownerName={owner} />;
  else {
    body = (
      <View style={{ flex: 1 }}>
        <View style={{ flex: 1 }}>
          {tab === 'chats' && <ChatsScreen onOpen={showChat} refreshKey={refreshKey} />}
          {tab === 'documents' && <DocumentsScreen />}
          {tab === 'scheduled' && <SchedulesScreen onOpenChat={showChat} />}
          {tab === 'settings' && <SettingsScreen onSignOut={signOut} />}
        </View>
        <View style={st.tabs}>
          {TABS.map((t) => (
            <Pressable key={t.id} style={st.tab} onPress={() => setTab(t.id)} accessibilityRole="tab" accessibilityState={{ selected: tab === t.id }}>
              <Text style={[st.tabGlyph, tab !== t.id && { opacity: 0.5 }]}>{t.glyph}</Text>
              <Text style={[st.tabLabel, tab === t.id && { color: BRAND.blue, fontWeight: '600' }]}>{t.label}</Text>
            </Pressable>
          ))}
        </View>
      </View>
    );
  }

  return (
    <SafeAreaProvider>
      <StatusBar style="dark" />
      <SafeAreaView style={st.root} edges={['top', 'bottom']}>{body}</SafeAreaView>
    </SafeAreaProvider>
  );
}

const st = StyleSheet.create({
  root: { flex: 1, backgroundColor: BRAND.white },
  center: { flex: 1, alignItems: 'center', justifyContent: 'center' },
  tabs: { flexDirection: 'row', borderTopWidth: 1, borderTopColor: BRAND.border, backgroundColor: BRAND.sidebar, paddingTop: 6 },
  tab: { flex: 1, alignItems: 'center', paddingVertical: 4 },
  tabGlyph: { fontSize: 20 },
  tabLabel: { fontSize: 11.5, color: BRAND.textSecondary, marginTop: 2 },
});
