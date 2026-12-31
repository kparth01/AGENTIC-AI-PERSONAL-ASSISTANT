import { useEffect, useRef, useState } from 'react';
import { ActivityIndicator, FlatList, KeyboardAvoidingView, Linking, Platform, Pressable, StyleSheet, Text,
  TextInput, View } from 'react-native';
import * as DocumentPicker from 'expo-document-picker';
import * as Sharing from 'expo-sharing';
import { api, downloadFile, errorText, streamChat, uploadFile } from '../api';
import Markdown from '../Markdown';
import { BRAND, RADIUS } from '../theme';
import type { Attachment, GeneratedFile, Message, Usage } from '../types';
import { Header, IconButton, Notice } from '../ui';

const k = (n = 0) => (n >= 1000 ? `${(n / 1000).toFixed(1)}k` : `${n}`);
const size = (n: number) => (n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`);

function usageLine(u: Usage) {
  const web = [];
  if (u.web_searches) web.push(`${u.web_searches} search${u.web_searches === 1 ? '' : 'es'}`);
  if (u.pages_read) web.push(`${u.pages_read} page${u.pages_read === 1 ? '' : 's'} read`);
  return `Tokens: ${k(u.input_tokens)} in · ${k(u.output_tokens)} out${web.length ? ` · web: ${web.join(', ')}` : ''}`;
}

function Downloads({ files }: { files: GeneratedFile[] }) {
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const open = async (f: GeneratedFile) => {
    setBusy(f.id);
    setError('');
    try {
      const uri = await downloadFile(f);
      if (await Sharing.isAvailableAsync()) await Sharing.shareAsync(uri, { mimeType: f.mime, dialogTitle: f.name });
    } catch (err) {
      setError(errorText(err, 'Download failed'));
    } finally {
      setBusy('');
    }
  };
  return (
    <View style={{ gap: 6, marginTop: 8 }}>
      {files.map((f) => (
        <Pressable key={f.id} onPress={() => open(f)} style={s.download} accessibilityRole="button">
          {busy === f.id ? <ActivityIndicator color={BRAND.blue} /> : <Text style={s.downloadText}>⬇︎  {f.name} · {size(f.size)}</Text>}
        </Pressable>
      ))}
      {error ? <Text style={{ color: BRAND.error, fontSize: 13 }}>{error}</Text> : null}
    </View>
  );
}

function Bubble({ m, streaming, status }: { m: Message; streaming?: boolean; status?: string }) {
  if (m.role === 'user') {
    return (
      <View style={s.userRow}>
        <View style={s.userBubble}>
          {m.attachments?.map((a) => <Text key={a.id} style={s.userAttach}>📎 {a.name}</Text>)}
          {m.content ? <Text style={s.userText}>{m.content}</Text> : null}
        </View>
      </View>
    );
  }
  const searchOnly = m.sources?.length && m.sources.every((x) => x.kind === 'search');
  return (
    <View style={s.botRow}>
      <View style={[s.botBubble, m.failed && { borderColor: BRAND.error, borderWidth: 1 }]}>
        {m.content ? <Markdown text={m.content} /> : null}
        {streaming && (
          <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8, marginTop: m.content ? 6 : 0 }}>
            <ActivityIndicator size="small" color={BRAND.blueDark} />
            {status ? <Text style={s.status}>{status}</Text> : null}
          </View>
        )}
        {!streaming && m.files?.length ? <Downloads files={m.files} /> : null}
        {!streaming && (m.sources?.length || m.usage) ? (
          <View style={s.meta}>
            {m.sources?.length ? <Text style={s.metaTitle}>{searchOnly ? 'Search results' : 'Sources'}</Text> : null}
            {m.sources?.map((src, i) => (
              <Text key={i} style={s.metaText} onPress={src.kind === 'doc' ? undefined : () => Linking.openURL(src.url)}>
                {i + 1}. <Text style={src.kind === 'doc' ? undefined : s.link}>{src.title || src.url}</Text>
                {src.kind === 'doc' ? ' [your document]' : src.kind === 'pdf' ? ' [PDF]' : ''}
              </Text>
            ))}
            {m.usage ? <Text style={[s.metaText, { color: BRAND.textSecondary, marginTop: 4 }]}>{usageLine(m.usage)}</Text> : null}
          </View>
        ) : null}
      </View>
    </View>
  );
}

type Pending = { key: string; name: string; status: 'uploading' | 'ready' | 'error'; att?: Attachment; error?: string };

export default function ChatScreen({ sessionId: initialId, onBack, ownerName }: {
  sessionId: string | null; onBack: () => void; ownerName: string;
}) {
  const [sessionId, setSessionId] = useState(initialId);
  const [topic, setTopic] = useState('');
  const [messages, setMessages] = useState<Message[]>([]);
  const [text, setText] = useState('');
  const [files, setFiles] = useState<Pending[]>([]);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState('');
  const [error, setError] = useState('');
  const abort = useRef<AbortController | null>(null);
  const list = useRef<FlatList<Message>>(null);

  useEffect(() => {
    if (!initialId) return;
    api<{ topic: string; messages: Message[] }>('GET', `/chats/${initialId}`)
      .then((c) => { setTopic(c.topic || ''); setMessages(c.messages); })
      .catch((err) => setError(errorText(err)));
  }, [initialId]);
  useEffect(() => () => abort.current?.abort(), []);

  const patchLast = (patch: Partial<Message> | ((m: Message) => Partial<Message>)) =>
    setMessages((prev) => {
      const next = [...prev];
      const last = next[next.length - 1];
      next[next.length - 1] = { ...last, ...(typeof patch === 'function' ? patch(last) : patch) };
      return next;
    });

  const attach = async () => {
    const res = await DocumentPicker.getDocumentAsync({ multiple: true, copyToCacheDirectory: true });
    if (res.canceled) return;
    for (const asset of res.assets.slice(0, 10)) {
      const key = `${asset.name}-${Date.now()}-${Math.random()}`;
      setFiles((prev) => [...prev, { key, name: asset.name, status: 'uploading' }]);
      uploadFile(asset.uri, asset.name, asset.mimeType || '')
        .then((att) => setFiles((prev) => prev.map((f) => (f.key === key ? { ...f, status: 'ready', att } : f))))
        .catch((err) => setFiles((prev) => prev.map((f) => (f.key === key ? { ...f, status: 'error', error: errorText(err) } : f))));
    }
  };

  const ready = files.filter((f) => f.status === 'ready' && f.att).map((f) => f.att!);
  const uploading = files.some((f) => f.status === 'uploading');
  const canSend = !busy && !uploading && (text.trim().length > 0 || ready.length > 0);

  const send = async () => {
    if (!canSend) return;
    const content = text.trim();
    setText('');
    setFiles([]);
    setError('');
    setBusy(true);
    setStatus('');
    setMessages((prev) => [...prev,
      { role: 'user', content, attachments: ready.map((a) => ({ id: a.id, name: a.name, kind: a.kind })) },
      { role: 'assistant', content: '' }]);
    const controller = new AbortController();
    abort.current = controller;
    try {
      await streamChat({ content, sessionId, attachments: ready.map((a) => a.id) }, (ev) => {
        if (ev.type === 'session') setSessionId(ev.sessionId);
        else if (ev.type === 'status') setStatus(ev.text);
        else if (ev.type === 'text') patchLast((m) => ({ content: m.content + ev.delta }));
        else if (ev.type === 'reset') patchLast({ content: '' });
        else if (ev.type === 'done') {
          patchLast({ content: ev.reply, sources: ev.sources, files: ev.files, usage: ev.usage, failed: ev.failed });
          if (ev.topic) setTopic(ev.topic);
        }
      }, controller.signal);
    } catch (err: any) {
      if (err?.name === 'AbortError') patchLast((m) => ({ content: m.content ? `${m.content}\n\n*(stopped)*` : '*(stopped)*' }));
      else patchLast({ content: errorText(err), failed: true });
    } finally {
      setBusy(false);
      setStatus('');
      abort.current = null;
    }
  };

  const empty = messages.length === 0;
  return (
    <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
      <Header title={topic || (empty ? undefined : 'Chat')} left={<IconButton label="Back" glyph="‹" onPress={onBack} />} />
      {error ? <View style={{ padding: 12 }}><Notice text={error} onClose={() => setError('')} /></View> : null}
      {empty ? (
        <View style={s.emptyWrap}>
          <Text style={s.greeting}>How can I help you today{ownerName ? `, ${ownerName}` : ''}?</Text>
        </View>
      ) : (
        <FlatList ref={list} data={messages} keyExtractor={(_, i) => String(i)} contentContainerStyle={{ padding: 12, gap: 10 }}
          onContentSizeChange={() => list.current?.scrollToEnd({ animated: true })}
          renderItem={({ item, index }) => (
            <Bubble m={item} streaming={busy && index === messages.length - 1} status={status} />
          )} />
      )}
      <View style={s.composer}>
        {files.length > 0 && (
          <View style={s.chips}>
            {files.map((f) => (
              <Pressable key={f.key} onPress={() => setFiles((prev) => prev.filter((x) => x.key !== f.key))}
                style={[s.chip, f.status === 'error' && { borderColor: BRAND.error }]}>
                <Text style={s.chipText} numberOfLines={1}>
                  {f.status === 'uploading' ? '⏳ ' : f.status === 'error' ? '⚠︎ ' : f.att?.documentId ? '📚 ' : '📎 '}{f.name}  ✕
                </Text>
              </Pressable>
            ))}
          </View>
        )}
        <TextInput style={s.input} value={text} onChangeText={setText} placeholder="Message Jarvis" multiline
          placeholderTextColor={BRAND.textSecondary} />
        <View style={s.actions}>
          <IconButton label="Attach files" glyph="＋" onPress={attach} disabled={busy} />
          <View style={{ flex: 1 }} />
          {busy ? (
            <Pressable accessibilityLabel="Stop" onPress={() => abort.current?.abort()} style={[s.send, { backgroundColor: BRAND.text }]}>
              <Text style={s.sendText}>■</Text>
            </Pressable>
          ) : (
            <Pressable accessibilityLabel="Send" onPress={send} disabled={!canSend} style={[s.send, !canSend && { opacity: 0.4 }]}>
              <Text style={s.sendText}>↑</Text>
            </Pressable>
          )}
        </View>
      </View>
    </KeyboardAvoidingView>
  );
}

const s = StyleSheet.create({
  userRow: { alignItems: 'flex-end' },
  userBubble: { backgroundColor: BRAND.blue, borderRadius: 18, borderBottomRightRadius: 6, paddingHorizontal: 14, paddingVertical: 10, maxWidth: '85%' },
  userText: { color: BRAND.white, fontSize: 15.5, lineHeight: 22 },
  userAttach: { color: '#e3eefa', fontSize: 13, marginBottom: 4 },
  botRow: { alignItems: 'flex-start' },
  botBubble: { backgroundColor: BRAND.assistantBubble, borderRadius: 18, borderBottomLeftRadius: 6, paddingHorizontal: 14, paddingVertical: 10, maxWidth: '92%' },
  status: { fontSize: 13.5, fontStyle: 'italic', color: '#334155', flexShrink: 1 },
  meta: { marginTop: 8, paddingTop: 8, borderTopWidth: 1, borderTopColor: 'rgba(0,0,0,0.12)' },
  metaTitle: { fontSize: 12.5, fontWeight: '600', color: BRAND.text },
  metaText: { fontSize: 12.5, color: BRAND.text },
  link: { color: BRAND.blueDark, textDecorationLine: 'underline' },
  download: { backgroundColor: BRAND.white, borderRadius: 8, borderWidth: 1, borderColor: BRAND.blue, paddingVertical: 8, paddingHorizontal: 12, alignSelf: 'flex-start' },
  downloadText: { color: BRAND.blueDark, fontWeight: '600', fontSize: 14 },
  emptyWrap: { flex: 1, justifyContent: 'center', alignItems: 'center', padding: 24 },
  greeting: { fontSize: 24, fontWeight: '600', color: BRAND.text, textAlign: 'center' },
  composer: { margin: 10, borderRadius: 18, borderWidth: 1, borderColor: BRAND.border, backgroundColor: BRAND.white, padding: 10,
              shadowColor: '#000', shadowOpacity: 0.06, shadowRadius: 8, shadowOffset: { width: 0, height: 2 } },
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: 6, marginBottom: 6 },
  chip: { borderWidth: 1, borderColor: BRAND.border, borderRadius: 14, paddingHorizontal: 10, paddingVertical: 4, maxWidth: '100%' },
  chipText: { fontSize: 13, color: BRAND.text },
  input: { fontSize: 16, maxHeight: 140, minHeight: 36, color: BRAND.text, paddingHorizontal: 4 },
  actions: { flexDirection: 'row', alignItems: 'center', marginTop: 6 },
  send: { width: 36, height: 36, borderRadius: 18, backgroundColor: BRAND.blue, alignItems: 'center', justifyContent: 'center' },
  sendText: { color: BRAND.white, fontSize: 18, fontWeight: '700' },
});
