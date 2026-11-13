import { Animated, StyleSheet, View } from 'react-native';

import { colors } from '../theme';

interface CaptureRingProps {
  /** 0 → 1 over the countdown. */
  progress: Animated.Value;
  size: number;
}

/**
 * A green ring that sweeps once around the shutter while auto-capture counts down. Two
 * half-rings rotate in turn, which draws a filling circle without an SVG library.
 */
export function CaptureRing({ progress, size }: CaptureRingProps) {
  const half = { width: size, height: size, borderRadius: size / 2 };
  const firstHalf = progress.interpolate({ inputRange: [0, 0.5, 1], outputRange: ['0deg', '180deg', '180deg'] });
  const secondHalf = progress.interpolate({ inputRange: [0, 0.5, 1], outputRange: ['0deg', '0deg', '180deg'] });
  return (
    <View testID="capture-ring" pointerEvents="none" style={[styles.wrap, half]} accessibilityLabel="Taking the photo">
      <View style={[styles.clip, { width: size / 2, height: size, left: size / 2 }]}>
        <Animated.View style={[styles.ring, half, { left: -size / 2, transform: [{ rotate: firstHalf }] }]} />
      </View>
      <View style={[styles.clip, { width: size / 2, height: size, left: 0 }]}>
        <Animated.View style={[styles.ring, half, { transform: [{ rotate: secondHalf }] }]} />
      </View>
    </View>
  );
}

const RING = 5;

const styles = StyleSheet.create({
  wrap: { position: 'absolute' },
  clip: { position: 'absolute', top: 0, overflow: 'hidden' },
  ring: {
    position: 'absolute',
    top: 0,
    borderWidth: RING,
    borderColor: 'transparent',
    borderTopColor: colors.success,
    borderRightColor: colors.success,
  },
});
