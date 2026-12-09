import React from 'react';
import { View, Text, StyleSheet, Switch, Alert } from 'react-native';
import { colors, spacing } from '../theme';
import { useELO } from '../context/ELOContext';

export const PrivacyCard: React.FC = () => {
  const {
    isMuted,
    setMuteMicrophone,
    isConnected,
  } = useELO();

  const handleToggleMute = async (val: boolean) => {
    try {
      await setMuteMicrophone(val);
    } catch (err: any) {
      Alert.alert('Failed', err.message || 'Could not update.');
    }
  };

  return (
    <View style={styles.container}>
      <View style={styles.row}>
        <View style={styles.copy}>
          <Text style={styles.label}>Exclude from report</Text>
          <Text style={styles.hint}>Report storage is not available on this ELO Core.</Text>
        </View>
        <Switch value={false} disabled />
      </View>

      <View style={styles.separator} />

      <View style={styles.row}>
        <View>
          <Text style={[styles.label, isMuted && styles.labelDanger]}>
            Mute microphone
          </Text>
          {isMuted && (
            <Text style={styles.dangerHint}>New voice capture disabled</Text>
          )}
        </View>
        <Switch
          value={isMuted}
          onValueChange={handleToggleMute}
          disabled={!isConnected}
          trackColor={{ false: colors.border, true: colors.accentMuted }}
          thumbColor={isMuted ? colors.accent : colors.textMuted}
        />
      </View>
    </View>
  );
};

const styles = StyleSheet.create({
  container: {
    marginHorizontal: spacing.lg,
    paddingVertical: spacing.sm,
  },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingVertical: spacing.md,
  },
  separator: {
    height: 1,
    backgroundColor: colors.borderLight,
  },
  label: {
    fontSize: 15,
    fontWeight: '500',
    color: colors.textPrimary,
  },
  labelDanger: {
    color: colors.accent,
  },
  copy: {
    flex: 1,
    paddingRight: spacing.md,
  },
  hint: {
    fontSize: 12,
    color: colors.textMuted,
    marginTop: 3,
    lineHeight: 17,
  },
  dangerHint: {
    fontSize: 12,
    color: colors.accent,
    marginTop: 2,
    fontWeight: '400',
  },
});
