import Ionicons from '@expo/vector-icons/Ionicons';
import { ActivityIndicator, StyleSheet, Text, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { colors, radius, space, styles as shared } from '../theme';
import { Button } from '../ui/Button';

interface ConnectScreenProps {
  /** Why the first connection failed; null while it is still being set up. */
  error: string | null;
  onRetry: () => void;
  /** Enter another server and key by hand. */
  onManual: () => void;
}

/** First launch: the app is setting itself up with the built-in server (#272). */
export function ConnectScreen({ error, onRetry, onManual }: ConnectScreenProps) {
  return (
    <SafeAreaView style={shared.screen} edges={['top', 'bottom']}>
      <View style={[shared.content, styles.content]}>
        <Text style={shared.eyebrow}>ArtLens</Text>
        <Text style={shared.title}>{error ? 'Could not connect' : 'Getting ready…'}</Text>
        {error ? (
          <>
            <View accessible accessibilityRole="alert" style={styles.error}>
              <Ionicons name="alert-circle-outline" size={20} color={colors.error} />
              <Text style={[shared.error, styles.errorText]}>{error}</Text>
            </View>
            <Button label="Try again" onPress={onRetry} />
            <Button label="Enter a server by hand" variant="quiet" icon="settings-outline" onPress={onManual} />
          </>
        ) : (
          <ActivityIndicator accessibilityLabel="Setting up ArtLens" color={colors.ink} style={styles.spinner} />
        )}
      </View>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  content: { paddingTop: space.xxl, gap: space.lg },
  spinner: { marginTop: space.xl },
  error: { flexDirection: 'row', gap: space.sm, alignItems: 'flex-start', backgroundColor: colors.errorSoft, borderRadius: radius.md, padding: space.md },
  errorText: { flex: 1, marginTop: 0 },
});
