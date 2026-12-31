import { useState } from 'react';
import { KeyboardAvoidingView, Platform, StyleSheet, Text, TextInput, View } from 'react-native';
import { api, DEFAULT_API_URL, errorText, saveCredentials } from '../api';
import { BRAND, RADIUS } from '../theme';
import { Button, Logo, Notice } from '../ui';

// Same access key as the web app (APP_ACCESS_KEY). It's kept in the phone's secure storage.
export default function LoginScreen({ onSignedIn }: { onSignedIn: () => void }) {
  const [key, setKey] = useState('');
  const [url, setUrl] = useState(DEFAULT_API_URL);
  const [showUrl, setShowUrl] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const submit = async () => {
    setBusy(true);
    setError('');
    try {
      await saveCredentials(url, key);
      await api('GET', '/auth/check');
      onSignedIn();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <KeyboardAvoidingView behavior={Platform.OS === 'ios' ? 'padding' : undefined} style={s.wrap}>
      <View style={s.box}>
        <Logo />
        <Text style={s.lead}>Enter the access key you use for the Jarvis web app.</Text>
        {error ? <Notice text={error} /> : null}
        <TextInput style={s.input} value={key} onChangeText={setKey} placeholder="Access key" secureTextEntry
          autoCapitalize="none" autoCorrect={false} onSubmitEditing={submit} returnKeyType="go" />
        {showUrl && (
          <TextInput style={s.input} value={url} onChangeText={setUrl} placeholder="API URL" autoCapitalize="none"
            autoCorrect={false} keyboardType="url" />
        )}
        <Button label="Sign in" onPress={submit} busy={busy} disabled={!key.trim()} />
        <Text style={s.link} onPress={() => setShowUrl((v) => !v)}>{showUrl ? 'Hide server' : 'Server settings'}</Text>
      </View>
    </KeyboardAvoidingView>
  );
}

const s = StyleSheet.create({
  wrap: { flex: 1, justifyContent: 'center', backgroundColor: BRAND.sidebar, padding: 20 },
  box: { backgroundColor: BRAND.white, borderRadius: 16, padding: 20, gap: 12, borderWidth: 1, borderColor: BRAND.border },
  lead: { fontSize: 15, color: BRAND.textSecondary },
  input: { borderWidth: 1, borderColor: BRAND.border, borderRadius: RADIUS, padding: 12, fontSize: 16, color: BRAND.text },
  link: { textAlign: 'center', color: BRAND.blueDark, fontSize: 14, marginTop: 4 },
});
