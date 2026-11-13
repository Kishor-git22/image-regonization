import { Ionicons } from '@expo/vector-icons';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { features } from '../features';
import { type FrameMode, frameModeOptions } from '../frameModes';
import { colors, radius, space } from '../theme';

const ICONS = {
  portrait: 'phone-portrait-outline',
  landscape: 'phone-landscape-outline',
  auto: 'sparkles-outline',
} as const;

interface FrameModePickerProps {
  mode: FrameMode;
  onChange: (mode: FrameMode) => void;
}

/** Portrait / Landscape switch in the camera's top bar, outside the camera view. */
export function FrameModePicker({ mode, onChange }: FrameModePickerProps) {
  if (!features.frameModes) return <View />;
  return (
    <View style={styles.group} accessibilityRole="radiogroup" accessibilityLabel="Frame shape">
      {frameModeOptions().map((option) => {
        const selected = option.mode === mode;
        const tint = selected ? colors.chrome : colors.onChrome;
        return (
          <Pressable
            key={option.mode}
            accessibilityRole="radio"
            accessibilityLabel={option.label}
            accessibilityState={{ selected }}
            onPress={() => onChange(option.mode)}
            style={[styles.option, selected && styles.selected]}
          >
            <Ionicons name={ICONS[option.mode]} size={16} color={tint} />
            <Text style={[styles.label, { color: tint }]}>{option.label}</Text>
          </Pressable>
        );
      })}
    </View>
  );
}

const styles = StyleSheet.create({
  group: { flexDirection: 'row', backgroundColor: 'rgba(244,240,232,0.14)', borderRadius: radius.pill, padding: 3 },
  option: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    paddingVertical: 7,
    paddingHorizontal: space.md,
    borderRadius: radius.pill,
  },
  selected: { backgroundColor: colors.onChrome },
  label: { fontSize: 14, fontWeight: '600' },
});
