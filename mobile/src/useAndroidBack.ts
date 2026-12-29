import { useEffect, useRef } from 'react';
import { BackHandler } from 'react-native';

/**
 * Android's Back button or gesture. `goBack` returns true once it has gone back a page; false lets
 * Android do its usual thing and leave the app. iPhones have no such button, so nothing happens there.
 */
export function useAndroidBack(goBack: () => boolean) {
  const latest = useRef(goBack);
  useEffect(() => {
    latest.current = goBack;
  });
  useEffect(() => {
    const listener = BackHandler.addEventListener('hardwareBackPress', () => latest.current());
    return () => listener.remove();
  }, []);
}
