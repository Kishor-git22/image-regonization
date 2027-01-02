import Ionicons from '@expo/vector-icons/Ionicons';
import { type ComponentRef, useRef } from 'react';
import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';

import { features } from '../features';
import { type FrameMode, frameModeOptions } from '../frameModes';
import { colors, radius, space } from '../theme';

const ICONS = {
  portrait: 'phone-portrait-outline',
  landscape: 'phone-landscape-outline',
  auto: 'sparkles-outline',
  'hands-free': 'hand-left-outline',
} as const;

interface FrameModePickerProps {
  mode: FrameMode;
  onChange: (mode: FrameMode) => void;
  /** With large text: take the full width the modes need, so the bar moves the other buttons below. */
  ownRow?: boolean;
}

/** Portrait / Landscape switch in the camera's top bar, outside the camera view. */
export function FrameModePicker(props: FrameModePickerProps) {
  return features.frameModes ? <ModeRow {...props} /> : <View />;
}

function ModeRow({ mode, onChange, ownRow = false }: FrameModePickerProps) {
  const scroll = useRef<ComponentRef<typeof ScrollView>>(null);
  // Measured widths, to scroll the chosen shape fully into view when the row is wider than the screen leaves room for.
  const sizes = useRef({ view: 0, content: 0, options: {} as Partial<Record<FrameMode, { x: number; width: number }>> });

  function showChosen() {
    const { view, content, options } = sizes.current;
    const chosen = options[mode];
    if (!chosen || !view || !content) return;
    const centred = chosen.x + chosen.width / 2 - view / 2;
    scroll.current?.scrollTo({ x: Math.max(0, Math.min(centred, content - view)) });
  }

  return (
    <ScrollView
      ref={scroll}
      horizontal
      showsHorizontalScrollIndicator={false}
      style={[styles.scroll, ownRow && styles.ownRow]}
      contentContainerStyle={styles.group}
      accessibilityRole="radiogroup"
      accessibilityLabel="Frame shape"
      onLayout={(e) => {
        sizes.current.view = e.nativeEvent.layout.width;
        showChosen();
      }}
      onContentSizeChange={(width) => {
        sizes.current.content = width;
        showChosen();
      }}
    >
      {frameModeOptions().map((option) => {
        const selected = option.mode === mode;
        const tint = selected ? colors.chrome : colors.onChrome;
        return (
          <Pressable
            key={option.mode}
            accessibilityRole="radio"
            accessibilityLabel={option.label}
            accessibilityState={{ checked: selected }}
            onPress={() => onChange(option.mode)}
            onLayout={(e) => {
              // Choosing a shape moves its name, so the options are measured again after every change.
              sizes.current.options[option.mode] = e.nativeEvent.layout;
              showChosen();
            }}
            style={[styles.option, selected && styles.selected]}
          >
            <Ionicons name={ICONS[option.mode]} size={16} color={tint} />
            {/* Only the chosen mode is named, so all modes fit beside Gallery on a narrow phone; each keeps its spoken name. */}
            {selected ? <Text style={[styles.label, { color: tint }]}>{option.label}</Text> : null}
          </Pressable>
        );
      })}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  scroll: { flexShrink: 1, marginRight: space.xs, backgroundColor: 'rgba(244,240,232,0.14)', borderRadius: radius.pill },
  // A child that may shrink never makes its row wrap, so here it keeps its width, up to the whole row.
  ownRow: { flexShrink: 0, maxWidth: '100%', marginRight: 0 },
  group: { flexDirection: 'row', padding: 3 },
  option: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    paddingVertical: 7,
    paddingHorizontal: 10,
    // Icon-only options must still be a comfortable tap target (Android 48 dp).
    minWidth: 48,
    minHeight: 48,
    justifyContent: 'center',
    borderRadius: radius.pill,
  },
  selected: { backgroundColor: colors.onChrome },
  label: { fontSize: 13, fontWeight: '600' },
});
