import Ionicons from '@expo/vector-icons/Ionicons';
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
}

/** Portrait / Landscape switch in the camera's top bar, outside the camera view. */
export function FrameModePicker({ mode, onChange }: FrameModePickerProps) {
  if (!features.frameModes) return <View />;
  return (
    <ScrollView horizontal showsHorizontalScrollIndicator={false} style={styles.scroll} contentContainerStyle={styles.group} accessibilityRole="radiogroup" accessibilityLabel="Frame shape">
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
  scroll: { flexShrink: 1, marginRight: space.sm, backgroundColor: 'rgba(244,240,232,0.14)', borderRadius: radius.pill },
  group: { flexDirection: 'row', padding: 3 },
  option: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    paddingVertical: 7,
    paddingHorizontal: 10,
    // Icon-only options must still be a comfortable tap target (iOS 44 pt).
    minWidth: 44,
    minHeight: 44,
    justifyContent: 'center',
    borderRadius: radius.pill,
  },
  selected: { backgroundColor: colors.onChrome },
  label: { fontSize: 13, fontWeight: '600' },
});
