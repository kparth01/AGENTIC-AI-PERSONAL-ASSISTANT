import { useEffect, useState } from 'react';
import { ScrollView, Text, View } from 'react-native';
import { api, errorText, getApiUrl } from '../api';
import { BRAND } from '../theme';
import { Button, Card, Header, Notice } from '../ui';
import { s } from './DocumentsScreen';

type Status = { provider: string; model: string; telegram: string; owner: string };

export default function SettingsScreen({ onSignOut }: { onSignOut: () => void }) {
  const [status, setStatus] = useState<Status | null>(null);
  const [error, setError] = useState('');
  useEffect(() => { api<Status>('GET', '/status').then(setStatus).catch((e) => setError(errorText(e))); }, []);
  const row = (label: string, value?: string) => (
    <View style={[s.row, { paddingVertical: 6 }]}>
      <Text style={[s.muted, { width: 90 }]}>{label}</Text>
      <Text style={[s.name, { flex: 1 }]} selectable>{value || '…'}</Text>
    </View>
  );
  return (
    <View style={{ flex: 1 }}>
      <Header title="Settings" />
      <ScrollView contentContainerStyle={{ padding: 14 }}>
        {error ? <Notice text={error} /> : null}
        <Card title="Assistant">
          {row('Owner', status?.owner)}
          {row('Model', status ? `${status.model} (${status.provider})` : undefined)}
          {row('Telegram', status?.telegram)}
          {row('Server', getApiUrl())}
        </Card>
        <Card title="This phone">
          <Text style={[s.muted, { marginBottom: 10 }]}>The access key is stored in the phone's secure storage. Custom instructions, memory and the model are set in the web app.</Text>
          <Button label="Sign out" kind="danger" onPress={onSignOut} />
        </Card>
        <Text style={{ textAlign: 'center', color: BRAND.textSecondary, fontSize: 12 }}>Jarvis mobile v11</Text>
      </ScrollView>
    </View>
  );
}
