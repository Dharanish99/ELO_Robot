import React from 'react';
import { View, Text, StyleSheet } from 'react-native';
import { colors, radius, spacing } from '../theme';

interface SubsystemStatusBarProps {
  aiConnected: boolean | null;
  audioReady: boolean | null;
  isConnected: boolean;
  displayConnected?: boolean | null;
  cameraReady?: boolean | null;
}

interface SubsystemDotProps {
  active: boolean | null;
  label: string;
  value: string;
}

const SubsystemDot: React.FC<SubsystemDotProps> = ({ active, label, value }) => (
  <View style={styles.subsystemItem} accessibilityLabel={`${label} ${value}`}>
    <View
      style={[
        styles.dot,
        {
          backgroundColor:
            active === true ? colors.dotOnline : active === false ? colors.dotOffline : colors.stateUnknown,
        },
      ]}
    />
    <Text style={styles.subsystemLabel}>{label}</Text>
    <Text
      style={[
        styles.subsystemValue,
        { color: active === true ? colors.textPrimary : colors.textMuted },
      ]}
    >
      {value}
    </Text>
  </View>
);

export const SubsystemStatusBar: React.FC<SubsystemStatusBarProps> = ({
  aiConnected,
  audioReady,
  isConnected,
  displayConnected,
  cameraReady,
}) => {
  const effectiveAi = isConnected ? aiConnected : null;
  const effectiveAudio = isConnected ? audioReady : null;
  const effectiveDisplay = isConnected ? (displayConnected ?? null) : null;
  const effectiveCamera = isConnected ? (cameraReady ?? null) : null;
  const label = (value: boolean | null, online: string, offline: string) =>
    value === true ? online : value === false ? offline : 'Unknown';

  // Show 4 subsystems if display/camera data is available, else 2
  const showExtended = displayConnected !== undefined || cameraReady !== undefined;

  return (
    <View style={styles.container}>
      <SubsystemDot
        active={effectiveAi}
        label="AI"
        value={label(effectiveAi, 'Connected', 'Offline')}
      />

      <View style={styles.divider} />

      <SubsystemDot
        active={effectiveAudio}
        label="Audio"
        value={label(effectiveAudio, 'Ready', 'Offline')}
      />

      {showExtended && (
        <>
          <View style={styles.divider} />
          <SubsystemDot
            active={effectiveCamera}
            label="Camera"
            value={label(effectiveCamera, 'Ready', 'Offline')}
          />
          <View style={styles.divider} />
          <SubsystemDot
            active={effectiveDisplay}
            label="Display"
            value={label(effectiveDisplay, 'On', 'Offline')}
          />
        </>
      )}
    </View>
  );
};

const styles = StyleSheet.create({
  container: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-around',
    backgroundColor: colors.surfaceElevated,
    borderRadius: radius.md,
    paddingVertical: spacing.md,
    paddingHorizontal: spacing.lg,
    marginHorizontal: spacing.lg,
    marginTop: spacing.md,
    borderWidth: 1,
    borderColor: colors.borderLight,
  },
  subsystemItem: {
    flexDirection: 'row',
    alignItems: 'center',
  },
  dot: {
    width: 6,
    height: 6,
    borderRadius: 3,
    marginRight: spacing.xs + 2,
  },
  subsystemLabel: {
    fontSize: 12,
    color: colors.textSecondary,
    fontWeight: '500',
    marginRight: 4,
  },
  subsystemValue: {
    fontSize: 12,
    fontWeight: '700',
  },
  divider: {
    width: 1,
    height: 14,
    backgroundColor: colors.borderStrong,
  },
});
