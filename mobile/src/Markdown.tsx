// A small, safe Markdown renderer (headings, lists, code blocks, bold, italic, inline code, links),
// matching what the web app renders. Builds native Text elements; never evaluates HTML.
import type React from "react";
import { Linking, StyleSheet, Text, View } from "react-native";
import { BRAND, MONO } from './theme';

type Inline = string | { t: 'b' | 'i' | 'code'; v: string } | { t: 'a'; v: string; href: string };

function inline(text: string): Inline[] {
  const out: Inline[] = [];
  const re = /(\*\*([^*]+)\*\*|`([^`]+)`|\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)|\*([^*\s][^*]*)\*|(https?:\/\/[^\s)]+))/g;
  let last = 0;
  let m: RegExpExecArray | null;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index));
    if (m[2]) out.push({ t: 'b', v: m[2] });
    else if (m[3]) out.push({ t: 'code', v: m[3] });
    else if (m[4]) out.push({ t: 'a', v: m[4], href: m[5] });
    else if (m[6]) out.push({ t: 'i', v: m[6] });
    else if (m[7]) out.push({ t: 'a', v: m[7], href: m[7] });
    last = re.lastIndex;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

function Line({ text, style }: { text: string; style?: object }) {
  return (
    <Text style={[styles.p, style]}>
      {inline(text).map((part, i) => {
        if (typeof part === 'string') return part;
        if (part.t === 'b') return <Text key={i} style={styles.b}>{part.v}</Text>;
        if (part.t === 'i') return <Text key={i} style={styles.i}>{part.v}</Text>;
        if (part.t === 'code') return <Text key={i} style={styles.code}>{part.v}</Text>;
        const href = part.t === 'a' ? part.href : '';
        return <Text key={i} style={styles.a} onPress={() => Linking.openURL(href)}>{part.v}</Text>;
      })}
    </Text>
  );
}

export default function Markdown({ text, color }: { text: string; color?: string }) {
  const lines = text.replace(/\r/g, '').split('\n');
  const blocks: React.ReactElement[] = [];
  let i = 0;
  const tint = color ? { color } : undefined;
  while (i < lines.length) {
    const line = lines[i];
    if (line.startsWith('```')) {
      const code: string[] = [];
      i += 1;
      while (i < lines.length && !lines[i].startsWith('```')) code.push(lines[i++]);
      i += 1;
      blocks.push(<View key={blocks.length} style={styles.pre}><Text style={styles.preText}>{code.join('\n')}</Text></View>);
      continue;
    }
    const heading = /^(#{1,6})\s+(.*)$/.exec(line);
    if (heading) {
      blocks.push(<Line key={blocks.length} text={heading[2]} style={[styles.h, tint, { fontSize: heading[1].length <= 2 ? 18 : 16 }]} />);
      i += 1;
      continue;
    }
    const item = /^\s*([-*•]|\d+[.)])\s+(.*)$/.exec(line);
    if (item) {
      blocks.push(
        <View key={blocks.length} style={styles.li}>
          <Text style={[styles.p, tint, styles.bullet]}>{/\d/.test(item[1]) ? item[1] : '•'}</Text>
          <View style={{ flex: 1 }}><Line text={item[2]} style={tint} /></View>
        </View>,
      );
      i += 1;
      continue;
    }
    if (!line.trim()) { i += 1; continue; }
    const para: string[] = [line];
    i += 1;
    while (i < lines.length && lines[i].trim() && !/^(```|#{1,6}\s|\s*([-*•]|\d+[.)])\s)/.test(lines[i])) para.push(lines[i++]);
    blocks.push(<Line key={blocks.length} text={para.join('\n')} style={tint} />);
  }
  return <View style={{ gap: 6 }}>{blocks}</View>;
}

const styles = StyleSheet.create({
  p: { fontSize: 15.5, lineHeight: 22, color: BRAND.text },
  b: { fontWeight: '700' },
  i: { fontStyle: 'italic' },
  code: { fontFamily: MONO, fontSize: 14, backgroundColor: 'rgba(0,0,0,0.06)' },
  a: { color: BRAND.blueDark, textDecorationLine: 'underline' },
  h: { fontWeight: '700', marginTop: 4 },
  li: { flexDirection: 'row', gap: 6, paddingLeft: 2 },
  bullet: { minWidth: 14 },
  pre: { backgroundColor: '#0f172a', borderRadius: 8, padding: 10 },
  preText: { fontFamily: MONO, fontSize: 13, color: '#e2e8f0' },
});
