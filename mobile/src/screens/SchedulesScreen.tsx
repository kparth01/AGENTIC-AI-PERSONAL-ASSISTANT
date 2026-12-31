import { useCallback, useEffect, useState } from 'react';
import { Alert, Pressable, RefreshControl, ScrollView, Switch, Text, View } from 'react-native';
import { api, errorText } from '../api';
import { BRAND } from '../theme';
import type { ScheduledTask } from '../types';
import { Card, Header, IconButton, Notice } from '../ui';
import { s } from './DocumentsScreen';

export default function SchedulesScreen({ onOpenChat }: { onOpenChat: (id: string) => void }) {
  const [items, setItems] = useState<ScheduledTask[] | null>(null);
  const [tz, setTz] = useState('');
  const [telegram, setTelegram] = useState(true);
  const [error, setError] = useState('');
  const [refreshing, setRefreshing] = useState(false);

  const load = useCallback(async () => {
    try {
      const r = await api<{ schedules: ScheduledTask[]; timezone: string; telegramTarget: boolean }>('GET', '/schedules');
      setItems(r.schedules);
      setTz(r.timezone);
      setTelegram(r.telegramTarget);
    } catch (err) { setError(errorText(err)); }
  }, []);
  useEffect(() => { load(); }, [load]);
  const fail = (e: unknown) => setError(errorText(e));

  const remove = (t: ScheduledTask) => Alert.alert('Delete scheduled task?', t.title, [
    { text: 'Cancel', style: 'cancel' },
    { text: 'Delete', style: 'destructive', onPress: () => api('DELETE', `/schedules/${t.scheduleId}`).then(load).catch(fail) },
  ]);

  return (
    <View style={{ flex: 1 }}>
      <Header title="Scheduled" />
      <ScrollView contentContainerStyle={{ padding: 14 }}
        refreshControl={<RefreshControl refreshing={refreshing} onRefresh={async () => { setRefreshing(true); await load(); setRefreshing(false); }} />}>
        <Text style={s.lead}>Ask in any chat, e.g. "every weekday at 9am send me AI news". Times are {tz || 'local'}; results go to your Telegram and the task's own chat.</Text>
        {error ? <Notice text={error} onClose={() => setError('')} /> : null}
        {!telegram && <Notice kind="warning" text="Telegram delivery isn't set up (TELEGRAM_ALLOWED_USER_IDS). Results are still saved in each task's chat." />}
        <Card title={items ? `${items.length} task${items.length === 1 ? '' : 's'}` : 'Tasks'}>
          {items === null && <Text style={s.muted}>Loading...</Text>}
          {items?.length === 0 && <Text style={s.muted}>No scheduled tasks yet.</Text>}
          {items?.map((t, i) => (
            <View key={t.scheduleId} style={[s.row, i > 0 && s.divider]}>
              <Pressable style={{ flex: 1 }} onPress={() => onOpenChat(t.sessionId)}>
                <Text style={s.name}>{t.title}</Text>
                <Text style={s.muted}>
                  {t.when}{t.deliverTo ? ` · to ${t.deliverTo}` : ''}
                  {t.enabled ? ` · next ${t.nextRunLocal}` : t.once && t.lastRunAt ? ' · done' : ' · paused'}
                  {t.lastStatus ? ` · last: ${t.lastStatus}` : ''}
                </Text>
              </Pressable>
              <Switch value={t.enabled} trackColor={{ true: BRAND.blue }} accessibilityLabel={`${t.enabled ? 'Pause' : 'Resume'} ${t.title}`}
                onValueChange={(v) => api('PATCH', `/schedules/${t.scheduleId}`, { enabled: v }).then(load).catch(fail)} />
              <IconButton label={`Delete ${t.title}`} glyph="🗑" onPress={() => remove(t)} />
            </View>
          ))}
        </Card>
      </ScrollView>
    </View>
  );
}
