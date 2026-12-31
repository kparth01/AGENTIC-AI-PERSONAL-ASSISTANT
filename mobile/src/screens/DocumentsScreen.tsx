import { useCallback, useEffect, useState } from 'react';
import { Alert, RefreshControl, ScrollView, StyleSheet, Text, View } from 'react-native';
import { api, errorText } from '../api';
import { BRAND } from '../theme';
import type { IndexedDocument } from '../types';
import { Card, Header, IconButton, Notice } from '../ui';

const day = (iso: string | null) => (iso ? new Date(iso).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' }) : '');

export default function DocumentsScreen() {
  const [docs, setDocs] = useState<IndexedDocument[] | null>(null);
  const [days, setDays] = useState(90);
  const [error, setError] = useState('');
  const [refreshing, setRefreshing] = useState(false);

  const load = useCallback(async () => {
    try {
      const r = await api<{ documents: IndexedDocument[]; retentionDays: number }>('GET', '/documents');
      setDocs(r.documents);
      setDays(r.retentionDays);
    } catch (err) { setError(errorText(err)); }
  }, []);
  useEffect(() => { load(); }, [load]);

  const remove = (d: IndexedDocument) => Alert.alert('Delete document?', `${d.name} will no longer be searchable.`, [
    { text: 'Cancel', style: 'cancel' },
    { text: 'Delete', style: 'destructive', onPress: () => api('DELETE', `/documents/${d.documentId}`).then(load).catch((e) => setError(errorText(e))) },
  ]);

  return (
    <View style={{ flex: 1 }}>
      <Header title="Documents" />
      <ScrollView contentContainerStyle={{ padding: 14 }}
        refreshControl={<RefreshControl refreshing={refreshing} onRefresh={async () => { setRefreshing(true); await load(); setRefreshing(false); }} />}>
        <Text style={s.lead}>Files you attach in a chat are indexed so Jarvis can answer from them. Each is deleted automatically {days} days after it was added.</Text>
        {error ? <Notice text={error} onClose={() => setError('')} /> : null}
        <Card title={docs ? `${docs.length} document${docs.length === 1 ? '' : 's'}` : 'Documents'}>
          {docs === null && <Text style={s.muted}>Loading...</Text>}
          {docs?.length === 0 && <Text style={s.muted}>Nothing indexed yet. Attach a PDF, text or code file in a chat with ＋.</Text>}
          {docs?.map((d, i) => (
            <View key={d.documentId} style={[s.row, i > 0 && s.divider]}>
              <View style={{ flex: 1 }}>
                <Text style={s.name}>{d.name}</Text>
                <Text style={s.muted}>{d.chunks} passage{d.chunks === 1 ? '' : 's'} · added {day(d.createdAt)} · deleted on {day(d.expiresAt)}</Text>
              </View>
              <IconButton label={`Delete ${d.name}`} glyph="🗑" onPress={() => remove(d)} />
            </View>
          ))}
        </Card>
      </ScrollView>
    </View>
  );
}

export const s = StyleSheet.create({
  lead: { fontSize: 14, color: BRAND.textSecondary, marginBottom: 14, lineHeight: 20 },
  muted: { fontSize: 13, color: BRAND.textSecondary },
  row: { flexDirection: 'row', alignItems: 'center', gap: 10, paddingVertical: 10 },
  divider: { borderTopWidth: 1, borderTopColor: BRAND.border },
  name: { fontSize: 15, color: BRAND.text },
});
