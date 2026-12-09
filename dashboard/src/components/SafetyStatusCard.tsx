import React from 'react';
import { View, Text, StyleSheet } from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { colors, radius, spacing } from '../theme';
import { RobotMode } from '../types';

interface SafetyStatusCardProps {
  obstacleDetected: boolean | null;
  obstacleDetail?: string | null;
  robotState: RobotMode;
  isConnected: boolean;
  stopConfirmed?: boolean | null;
}

export const SafetyStatusCard: React.FC<SafetyStatusCardProps> = ({
  obstacleDetected,
  obstacleDetail,
  robotState,
  isConnected,
  stopConfirmed,
}) => {
  const isEmergencyStop = robotState === 'stopped';
  const safetyUnknown = obstacleDetected === null || (!isConnected && obstacleDetected === false);
  const stopNotConfirmed = isEmergencyStop && stopConfirmed === false;

  return (
    <View style={styles.container}>
      <View style={styles.headerRow}>
        <View style={styles.titleWithIcon}>
          <Ionicons name="shield-checkmark-outline" size={18} color={colors.textSecondary} style={styles.headerIcon} />
          <Text style={styles.sectionTitle}>SAFETY & OBSTACLES</Text>
        </View>
        <Text style={styles.monitoringLabel}>{isConnected ? 'LIVE' : 'STALE'}</Text>
      </View>

      {stopNotConfirmed ? (
        <View style={styles.stopFailureBox}>
          <View style={styles.statusRow}>
            <Ionicons name="warning" size={20} color={colors.accent} style={styles.iconMargin} />
            <Text style={styles.stopFailureTitle}>STOP NOT CONFIRMED</Text>
          </View>
          <Text style={styles.unknownDetail}>The Pi could not confirm the motor stop command. Check ELO directly.</Text>
        </View>
      ) : obstacleDetected ? (
        <View style={styles.obstacleBox}>
          <View style={styles.statusRow}>
            <Ionicons name="warning" size={20} color={colors.accent} style={styles.iconMargin} />
            <Text style={styles.obstacleTitle}>OBSTACLE DETECTED</Text>
          </View>
          <Text style={styles.obstacleDetail}>
            {obstacleDetail || 'Path blocked. Motors auto-inhibited for child safety.'}
          </Text>
        </View>
      ) : safetyUnknown ? (
        <View style={styles.unknownBox}>
          <View style={styles.statusRow}>
            <Ionicons name="help-circle-outline" size={20} color={colors.stateUnknown} style={styles.iconMargin} />
            <Text style={styles.unknownTitle}>{isConnected ? 'SAFETY STATUS UNKNOWN' : 'SAFETY DATA STALE'}</Text>
          </View>
          <Text style={styles.unknownDetail}>
            {obstacleDetail || (isConnected
              ? 'Sensor readings are unavailable. Follow stays disabled until safety status is confirmed.'
              : 'ELO is offline. The last clear reading is no longer current; Follow stays disabled.')}
          </Text>
        </View>
      ) : isEmergencyStop ? (
        <View style={styles.stoppedBox}>
          <View style={styles.statusRow}>
            <Ionicons name="stop-circle" size={20} color={colors.textSecondary} style={styles.iconMargin} />
            <Text style={styles.stoppedTitle}>ROBOT STOPPED</Text>
          </View>
          <Text style={styles.stoppedDetail}>
            {stopConfirmed === true ? 'Pi confirmed the stop command.' : 'ELO reports stopped.'}
          </Text>
        </View>
      ) : (
        <View style={styles.clearBox}>
          <View style={styles.statusRow}>
            <Ionicons name="checkmark-circle" size={20} color={colors.dotOnline} style={styles.iconMargin} />
            <Text style={styles.clearTitle}>PATH CLEAR</Text>
          </View>
          <Text style={styles.clearDetail}>
            Ultrasonic and proximity safety active
          </Text>
        </View>
      )}
    </View>
  );
};

const styles = StyleSheet.create({
  container: {
    backgroundColor: colors.surface,
    borderRadius: radius.lg,
    padding: spacing.lg,
    marginHorizontal: spacing.lg,
    marginTop: spacing.md,
    borderWidth: 1,
    borderColor: colors.border,
  },
  headerRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginBottom: spacing.md,
  },
  titleWithIcon: {
    flexDirection: 'row',
    alignItems: 'center',
  },
  headerIcon: {
    marginRight: spacing.sm,
  },
  sectionTitle: {
    fontSize: 12,
    fontWeight: '700',
    color: colors.textSecondary,
    letterSpacing: 1.5,
  },
  monitoringLabel: {
    fontSize: 10,
    fontWeight: '700',
    color: colors.textMuted,
    letterSpacing: 1,
  },
  statusRow: {
    flexDirection: 'row',
    alignItems: 'center',
    marginBottom: spacing.xs,
  },
  iconMargin: {
    marginRight: spacing.sm,
  },
  obstacleBox: {
    backgroundColor: colors.accentMuted,
    borderWidth: 1,
    borderColor: 'rgba(255, 59, 48, 0.3)',
    borderRadius: radius.md,
    padding: spacing.md,
  },
  obstacleTitle: {
    fontSize: 14,
    fontWeight: '700',
    color: colors.accent,
    letterSpacing: 0.8,
  },
  obstacleDetail: {
    fontSize: 13,
    color: colors.textPrimary,
    opacity: 0.9,
    lineHeight: 18,
    marginTop: 2,
  },
  stoppedBox: {
    backgroundColor: colors.surfaceElevated,
    borderWidth: 1,
    borderColor: colors.borderLight,
    borderRadius: radius.md,
    padding: spacing.md,
  },
  stoppedTitle: {
    fontSize: 14,
    fontWeight: '700',
    color: colors.textSecondary,
    letterSpacing: 0.8,
  },
  stoppedDetail: {
    fontSize: 13,
    color: colors.textMuted,
    marginTop: 2,
  },
  stopFailureBox: {
    backgroundColor: colors.accentMuted,
    borderWidth: 1,
    borderColor: 'rgba(255, 59, 48, 0.3)',
    borderRadius: radius.md,
    padding: spacing.md,
  },
  stopFailureTitle: {
    fontSize: 14,
    fontWeight: '700',
    color: colors.accent,
    letterSpacing: 0.8,
  },
  unknownBox: {
    backgroundColor: 'rgba(148, 163, 184, 0.08)',
    borderWidth: 1,
    borderColor: 'rgba(148, 163, 184, 0.24)',
    borderRadius: radius.md,
    padding: spacing.md,
  },
  unknownTitle: {
    fontSize: 14,
    fontWeight: '700',
    color: colors.stateUnknown,
    letterSpacing: 0.5,
  },
  unknownDetail: {
    fontSize: 13,
    color: colors.textSecondary,
    marginTop: 2,
    lineHeight: 18,
  },
  clearBox: {
    backgroundColor: 'rgba(52, 199, 89, 0.05)',
    borderWidth: 1,
    borderColor: 'rgba(52, 199, 89, 0.2)',
    borderRadius: radius.md,
    padding: spacing.md,
  },
  clearTitle: {
    fontSize: 14,
    fontWeight: '700',
    color: colors.dotOnline,
    letterSpacing: 0.8,
  },
  clearDetail: {
    fontSize: 13,
    color: colors.textSecondary,
    marginTop: 2,
  },
});
