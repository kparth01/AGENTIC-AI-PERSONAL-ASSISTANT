import { useCallback, useEffect, useState } from 'react';
import { FlatList, Pressable, RefreshControl, StyleSheet, Text, View } from 'react-native';
import { api, errorText } from '../api';
import { BRAND } from '../theme';
import type { ChatSummary } from '../types';
import { Header, IconButton, Notice } from '../ui';

const when = (iso: string | null) => {
  if (!iso) return '';
  const d = new Date(iso.endsWith('Z') ? iso : `${iso}Z`);
  const today = new Date();
  return d.toDateString() === today.toDateString()
    ? d.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })
    : d.toLocaleDateString(undefined, { day: 'numeric', month: 'short' });
};

export default function ChatsScreen({ onOpen, refreshKey }: { onOpen: (id: string | null) => void; refreshKey: number }) {
  const [chats, setChats] = useState<ChatSummary[] | null>(null);
  const [error, setError] = useState('');
  const [refreshing, setRefreshing] = useState(false);

  const load = useCallback(async () => {
    try {
      setChats((await api<{ chats: ChatSummary[] }>('GET', '/chats')).chats);
      setError('');
    } catch (err) {
      setError(errorText(err));
    }
  }, []);
  useEffect(() => { load(); }, [load, refreshKey]);

  return (
    <View style={{ flex: 1 }}>
      <Header right={<IconButton label="New chat" glyph="✎" onPress={() => onOpen(null)} />} />
      {error ? <View style={{ padding: 12 }}><Notice text={error} onClose={() => setError('')} /></View> : null}
      <FlatList
        data={chats || []}
        keyExtractor={(c) => c.sessionId}
        refreshControl={<RefreshControl refreshing={refreshing} onRefresh={async () => { setRefreshing(true); await load(); setRefreshing(false); }} />}
        ListHeaderComponent={
          <Pressable style={s.newChat} onPress={() => onOpen(null)} accessibilityRole="button">
            <Text style={s.newChatText}>✎  New chat</Text>
          </Pressable>
        }
        ListEmptyComponent={chats ? <Text style={s.empty}>No chats yet.</Text> : <Text style={s.empty}>Loading...</Text>}
        renderItem={({ item }) => (
          <Pressable style={({ pressed }) => [s.row, pressed && { backgroundColor: BRAND.active }]} onPress={() => onOpen(item.sessionId)}>
            <Text style={s.topic} numberOfLines={1}>
              {item.channel === 'telegram' ? '✈︎ ' : ''}{item.topic || 'New Chat'}
            </Text>
            <Text style={s.when}>{when(item.updatedAt)}</Text>
          </Pressable>
        )}
      />
    </View>
  );
}

const s = StyleSheet.create({
  newChat: { margin: 12, padding: 14, borderRadius: 12, backgroundColor: BRAND.sidebar, borderWidth: 1, borderColor: BRAND.border },
  newChatText: { color: BRAND.blueDark, fontWeight: '600', fontSize: 15 },
  row: { flexDirection: 'row', alignItems: 'center', paddingHorizontal: 16, paddingVertical: 14, gap: 10,
         borderBottomWidth: StyleSheet.hairlineWidth, borderBottomColor: BRAND.border },
  topic: { flex: 1, fontSize: 15.5, color: BRAND.text },
  when: { fontSize: 12.5, color: BRAND.textSecondary },
  empty: { textAlign: 'center', color: BRAND.textSecondary, marginTop: 24 },
});
