package com.example.respeclive.alarm

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import com.example.respeclive.MainActivity
import com.example.respeclive.data.Alarm
import com.example.respeclive.data.AlarmRepository
import com.example.respeclive.data.AlarmType
import com.example.respeclive.data.RedialStore
import com.example.respeclive.data.WakeOverrides
import java.util.Calendar

object AlarmExtras {
    const val ID = "alarm_id"
    const val TYPE = "alarm_type"
    const val LABEL = "alarm_label"
    const val FROM_ALARM = "from_alarm"
    const val REDIAL = "redial"         // 바로 끊은 뒤 서버가 예약한 다시 걸기로 울림 (받기 없이 연결)
}

/** 알람으로 앱이 열렸을 때 화면 이동 요청 (token은 매번 달라서 같은 알람이 다시 와도 새 요청으로 인식) */
data class AlarmLaunch(
    val route: String,
    val label: String,
    val alarmId: Int = -1,
    val redial: Boolean = false,
    val token: Long = System.nanoTime()
)

object AlarmScheduler {
    private const val TEST_ID = 9999
    private const val SNOOZE_REQUEST_BASE = 100_000   // 스누즈는 정규 알람과 다른 요청 코드 (서로 덮어쓰지 않게)
    private const val REDIAL_REQUEST_BASE = 200_000   // 다시 걸기도 따로 (미루기 예약을 덮어쓰지 않게)
    const val SNOOZE_MINUTES = 5
    // 미루기 예약 기록 (재부팅하면 AlarmManager 예약이 사라져서 BootReceiver가 이걸로 다시 예약). 알람 id마다 시각·표시 문구
    private const val SNOOZE_PREFS = "snooze"
    private const val SNOOZE_SLACK_MS = 60_000L

    /**
     * 다음 울릴 시각 (켜진 요일 중 지금 이후 가장 가까운 시각).
     * 밤 대화로 하루만 바꾼 기상 시각(WakeOverrides)이 있으면 그날은 그 시각에 울림 (그날이 원래 쉬는 요일이어도)
     */
    fun nextTriggerMillis(alarm: Alarm, now: Long = System.currentTimeMillis()): Long? {
        val override = WakeOverrides.forAlarm(alarm)
        if (alarm.days.isEmpty() && override == null) return null
        val cal = Calendar.getInstance()
        for (offset in 0..7) {
            cal.timeInMillis = now
            cal.add(Calendar.DAY_OF_YEAR, offset)
            val isOverrideDay = override != null && WakeOverrides.dateKey(cal.time) == override.date
            cal.set(Calendar.HOUR_OF_DAY, if (isOverrideDay) override!!.hour else alarm.hour)
            cal.set(Calendar.MINUTE, if (isOverrideDay) override!!.minute else alarm.minute)
            cal.set(Calendar.SECOND, 0)
            cal.set(Calendar.MILLISECOND, 0)
            val dayIndex = (cal.get(Calendar.DAY_OF_WEEK) + 5) % 7 // 월=0 ... 일=6
            if ((isOverrideDay || dayIndex in alarm.days) && cal.timeInMillis > now) return cal.timeInMillis
        }
        return null
    }

    /** 실제로 울릴 시각: 굿나잇콜은 팝업에서 +10분으로 미룬 시각(BedtimeReminder)이 있으면 그 시각 */
    fun callTimeMillis(context: Context, alarm: Alarm, now: Long = System.currentTimeMillis()): Long? {
        if (alarm.type != AlarmType.BEDTIME) return nextTriggerMillis(alarm, now)
        val normal = nextTriggerMillis(alarm, now)
        return BedtimeReminder.shiftedTime(context, alarm.id, normal, now) ?: normal
    }

    fun schedule(context: Context, alarm: Alarm) {
        cancel(context, alarm.id)
        if (!alarm.enabled) {
            if (alarm.type == AlarmType.BEDTIME) BedtimeReminder.forget(context, alarm.id)
            return
        }
        val trigger = callTimeMillis(context, alarm) ?: return
        // 수신 화면에 보일 시각: 하루만 바꾼 날이면 바뀐 시각
        val cal = Calendar.getInstance().apply { timeInMillis = trigger }
        val label = Alarm.timeLabelOf(cal.get(Calendar.HOUR_OF_DAY), cal.get(Calendar.MINUTE))
        setAlarm(context, alarm.id, alarm.id, alarm.type, label, trigger)
    }

    /** "5분 뒤 다시 울리기". 알람 id는 그대로라 다시 울리면 같은 서버 세션을 받음 */
    fun scheduleSnooze(context: Context, alarmId: Int, label: String, minutes: Int = SNOOZE_MINUTES) {
        scheduleSnoozeAt(context, alarmId, label, System.currentTimeMillis() + minutes * 60_000L)
    }

    /** 말로 미루기: 정해진 시각에 오늘 한 번만 다시 울림 (버튼 미루기와 같은 자리를 써서 둘 중 마지막 것만 남음) */
    fun scheduleSnoozeAt(context: Context, alarmId: Int, label: String, triggerMillis: Long) {
        snoozePrefs(context).edit().putLong("at_$alarmId", triggerMillis).putString("label_$alarmId", label).apply()
        setAlarm(context, SNOOZE_REQUEST_BASE + alarmId.coerceAtLeast(0), alarmId, AlarmType.WAKE, label, triggerMillis)
    }

    /** 모닝콜 알람이 울림: 그 알람의 미루기 시각이 됐으면 기록을 지움 (정규 알람이 먼저 울린 것이면 미루기는 남겨 둠) */
    fun snoozeFired(context: Context, alarmId: Int) {
        val p = snoozePrefs(context)
        val at = p.getLong("at_$alarmId", 0L)
        if (at > 0 && at <= System.currentTimeMillis() + SNOOZE_SLACK_MS) forgetSnooze(context, alarmId)
    }

    private fun snoozePrefs(context: Context) =
        context.applicationContext.getSharedPreferences(SNOOZE_PREFS, Context.MODE_PRIVATE)

    private fun forgetSnooze(context: Context, alarmId: Int) {
        snoozePrefs(context).edit().remove("at_$alarmId").remove("label_$alarmId").apply()
    }

    /** 바로 끊으면 다시 걸기 (11/30): 서버가 정한 시각에 한 번. 울리면 받기 없이 모닝콜 연결 */
    fun scheduleRedial(context: Context, alarmId: Int, label: String, triggerMillis: Long) {
        setAlarm(context, REDIAL_REQUEST_BASE + alarmId.coerceAtLeast(0), alarmId, AlarmType.WAKE, label, triggerMillis, redial = true)
    }

    fun cancelRedial(context: Context, alarmId: Int) {
        cancelRequest(context, REDIAL_REQUEST_BASE + alarmId.coerceAtLeast(0))
    }

    /**
     * 알람을 지울 때(삭제·로그아웃·탈퇴·다른 기기에서 삭제): 정규 알람과 그 알람의 미루기·다시 걸기 예약까지 지움.
     * 다시 걸기는 서버에 알리지 않음 (다음 모닝콜 세션이 시작되면 서버가 남은 예약을 취소함).
     * 시각만 바꿀 때는 미루기를 남겨야 하므로 cancel을 씀
     */
    fun cancelAll(context: Context, id: Int) {
        cancel(context, id)
        cancelRequest(context, SNOOZE_REQUEST_BASE + id.coerceAtLeast(0))
        forgetSnooze(context, id)
        RedialStore.forget(context, id)
    }

    fun cancel(context: Context, id: Int) {
        BedtimeReminder.cancelLegacy(context, id)
        cancelRequest(context, id)
    }

    private fun cancelRequest(context: Context, requestCode: Int) {
        val am = context.getSystemService(Context.ALARM_SERVICE) as AlarmManager
        val pi = PendingIntent.getBroadcast(
            context, requestCode, Intent(context, AlarmReceiver::class.java),
            PendingIntent.FLAG_NO_CREATE or PendingIntent.FLAG_IMMUTABLE
        )
        if (pi != null) {
            am.cancel(pi)
            pi.cancel()
        }
    }

    fun rescheduleAll(context: Context) {
        AlarmRepository.alarms.forEach { schedule(context, it) }
    }

    /**
     * 재부팅·시간 변경 뒤 미루기 다시 예약 (BootReceiver가 rescheduleAll 다음에 부름).
     * 폰이 꺼진 동안 시각이 지났으면 정규 알람처럼 울리지 않고 기록만 지움
     */
    fun restoreSnoozes(context: Context) {
        val p = snoozePrefs(context)
        val now = System.currentTimeMillis()
        p.all.keys.filter { it.startsWith("at_") }.forEach { key ->
            val id = key.removePrefix("at_").toIntOrNull() ?: return@forEach
            val at = p.getLong(key, 0L)
            val label = p.getString("label_$id", null)
            if (at > now && label != null && AlarmRepository.get(id) != null) {
                setAlarm(context, SNOOZE_REQUEST_BASE + id.coerceAtLeast(0), id, AlarmType.WAKE, label, at)
            } else {
                forgetSnooze(context, id)
            }
        }
    }

    /** 테스트용: N초 뒤 모닝콜 (저장되지 않음) */
    fun scheduleTest(context: Context, seconds: Int = 10) {
        val trigger = System.currentTimeMillis() + seconds * 1000L
        val cal = Calendar.getInstance().apply { timeInMillis = trigger }
        val label = Alarm.timeLabelOf(cal.get(Calendar.HOUR_OF_DAY), cal.get(Calendar.MINUTE))
        setAlarm(context, TEST_ID, TEST_ID, AlarmType.WAKE, label, trigger)
    }

    fun describeRemaining(alarm: Alarm): String {
        val t = nextTriggerMillis(alarm) ?: return ""
        val totalMin = ((t - System.currentTimeMillis() + 59_999) / 60_000).toInt().coerceAtLeast(1)
        val d = totalMin / 1440
        val h = totalMin % 1440 / 60
        val m = totalMin % 60
        val parts = buildList {
            if (d > 0) add("${d}일")
            if (h > 0) add("${h}시간")
            if (m > 0 || (d == 0 && h == 0)) add("${m}분")
        }
        return parts.joinToString(" ") + " 후에 울려요."
    }

    private fun setAlarm(
        context: Context, requestCode: Int, id: Int, type: AlarmType, label: String, triggerAt: Long, redial: Boolean = false
    ) {
        val am = context.getSystemService(Context.ALARM_SERVICE) as AlarmManager

        val fire = PendingIntent.getBroadcast(
            context, requestCode,
            Intent(context, AlarmReceiver::class.java).apply {
                putExtra(AlarmExtras.ID, id)
                putExtra(AlarmExtras.TYPE, type.name)
                putExtra(AlarmExtras.LABEL, label)
                putExtra(AlarmExtras.REDIAL, redial)
            },
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        // 상태바 알람 아이콘을 눌렀을 때 열 화면
        val show = PendingIntent.getActivity(
            context, 0, Intent(context, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE
        )
        am.setAlarmClock(AlarmManager.AlarmClockInfo(triggerAt, show), fire)
    }
}