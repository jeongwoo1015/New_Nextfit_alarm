package com.example.respeclive.data

import android.content.Context
import com.example.respeclive.alarm.AlarmScheduler
import kotlinx.coroutines.launch
import java.util.Calendar

/**
 * 바로 끊으면 다시 걸기 (11/30). 첫 질문에 대답하기 전에 끊어서 서버가 다시 걸 시각(redial_at, 5분 뒤)을 주면
 * 그 시각에 로컬 알람을 예약하고, 울리면 받기 없이 모닝콜을 연결함 (POST /morning/sessions에 redial: true).
 * 예약은 한 번에 하나만 기기에 저장: 그 전에 다른 모닝콜 알람이 울리면 취소하고 서버에 알림
 */
object RedialStore {
    private const val PREFS = "redial"
    private const val KEY_ALARM = "alarm_id"
    private const val KEY_SESSION = "session_id"
    private const val KEY_AT = "at_ms"

    private fun prefs(context: Context) = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    /** 서버가 준 시각에 다시 걸기 알람 예약 */
    fun schedule(context: Context, alarmId: Int, sessionId: String, atMs: Long) {
        val app = context.applicationContext
        prefs(app).edit().putInt(KEY_ALARM, alarmId).putString(KEY_SESSION, sessionId).putLong(KEY_AT, atMs).apply()
        val cal = Calendar.getInstance().apply { timeInMillis = atMs }
        AlarmScheduler.scheduleRedial(app, alarmId, Alarm.timeLabelOf(cal.get(Calendar.HOUR_OF_DAY), cal.get(Calendar.MINUTE)), atMs)
    }

    /** 다시 걸기 알람이 울림: 예약 기록만 지움 (서버는 redial: true로 세션을 시작할 때 연결됨으로 바꿈) */
    fun fired(context: Context) {
        prefs(context.applicationContext).edit().clear().apply()
    }

    /** 재부팅·시간 변경 뒤 다시 예약. 폰이 꺼진 동안 시각이 지났으면 울리지 않고 기록만 지움 (서버는 다음 세션 시작 때 취소) */
    fun restore(context: Context) {
        val app = context.applicationContext
        val p = prefs(app)
        if (!p.contains(KEY_AT)) return
        val alarmId = p.getInt(KEY_ALARM, -1)
        val atMs = p.getLong(KEY_AT, 0L)
        if (atMs > System.currentTimeMillis() && AlarmRepository.get(alarmId) != null) {
            val cal = Calendar.getInstance().apply { timeInMillis = atMs }
            AlarmScheduler.scheduleRedial(app, alarmId, Alarm.timeLabelOf(cal.get(Calendar.HOUR_OF_DAY), cal.get(Calendar.MINUTE)), atMs)
        } else {
            p.edit().clear().apply()
        }
    }

    /** 알람을 지움(삭제·로그아웃·탈퇴): 그 알람의 다시 걸기를 기기에서만 지움 (로그아웃 뒤엔 서버에 알릴 수 없고, 서버는 다음 세션 시작 때 취소) */
    fun forget(context: Context, alarmId: Int) {
        val app = context.applicationContext
        val p = prefs(app)
        if (!p.contains(KEY_AT) || p.getInt(KEY_ALARM, -1) != alarmId) return
        p.edit().clear().apply()
        AlarmScheduler.cancelRedial(app, alarmId)
    }

    /** 다시 걸 시각 전에 다른 모닝콜 알람이 울림: 로컬 알람을 지우고 서버에 취소를 알림 (그 알람의 1회는 쓴 것) */
    fun cancel(context: Context) {
        val app = context.applicationContext
        val p = prefs(app)
        if (!p.contains(KEY_AT)) return
        val alarmId = p.getInt(KEY_ALARM, -1)
        val sessionId = p.getString(KEY_SESSION, null)
        p.edit().clear().apply()
        AlarmScheduler.cancelRedial(app, alarmId)
        sessionId?.let { sid -> ApiClient.scope.launch { RespecApi.cancelRedial(sid) } }
    }
}
