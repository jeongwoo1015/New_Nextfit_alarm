-- 대화 길이 밴딧, 바로 끊으면 다시 걸기(11/30 결정): 이미 01을 실행한 DB에 적용 (기존 데이터 그대로)
-- 서버 배포 전에 실행해야 한다(늦으면 대화 길이 학습 상태 저장이 키 CHECK에 걸린다)
--  1. RS_BANDIT_STATE 키: 대화 길이 밴딧 'length:user:{USER_ID}' 허용. 옛 코칭 밴딧 'user:{USER_ID}' 행은 지우지 않고 남긴다(발표 분석용)
--  2. RS_MORNING_SESSION
--     ANSWER_COUNT: 브리핑 통화에서 사용자가 대답한 횟수(transcript로 셈, 다시 건 통화와 합계). 대화 길이 준수 확인(계획 질문 수 ±1)
--     QUICK_HANGUP_COUNT: 바로 끊음 횟수(첫 질문에 대답하기 전에 사용자가 직접 끊음)
--     LAST_CALL_END_REASON: 마지막 통화 종료 이유 USER(종료 버튼·뒤로 가기) / ERROR(연결 오류) / INTERRUPTED(전화 수신 등)
--     REDIAL_STATUS, REDIAL_AT: 다시 걸기 SCHEDULED / CONNECTED / CANCELED와 다시 걸 시각(바로 끊은 뒤 5분). NULL = 다시 걸기 안 함
--  3. RS_USER_SETTING
--     REDIAL_ENABLED: 설정에서 끄면 FALSE(항상 꺼짐)
--     REDIAL_MODE: OFF / PENDING_ON(굿나잇콜 안내 대기) / ON
--     REDIAL_MODE_CHANGED_AT: 마지막으로 켜거나 끈 시각(그 뒤 받은 세션 3개 동안 다시 바꾸지 않음)
--     REDIAL_OFF_NOTICE_TRIES: 해제 안내 대기 중이면 지금까지 시도한 횟수(0부터), 대기 아니면 NULL
--     AUTO_INTENSITY는 쓰지 않는다(말 강도는 설정값 고정). 칸 삭제는 발표 뒤
--  4. RS_STRATEGY_LOG.EXCLUDED_REASON: 학습에서 뺀 이유(대답 횟수가 계획 질문 수 ±1을 벗어남 등). 있으면 보상을 다시 매기지 않는다.
--     REWARD는 이미 0~1 실수라 0.5도 그대로 저장된다. 대화 길이 선택지는 STRATEGY_ID에 남는다
-- 01_schema.sql에도 같은 내용이 들어 있으므로, 처음부터 만드는 DB에는 실행하지 않아도 된다


-- 1. 학습 상태 키
alter table rs_bandit_state drop constraint if exists rs_bandit_state_key;
alter table rs_bandit_state add constraint rs_bandit_state_key check (
  (state_key in ('global', 'wake:global') and user_id is null)
  or (user_id is not null and state_key in ('user:' || user_id::text, 'wake:user:' || user_id::text,
                                           'length:user:' || user_id::text))
);


-- 2. 아침 세션
alter table rs_morning_session
  add column if not exists answer_count smallint
    constraint rs_session_answer_count check (answer_count >= 0),
  add column if not exists quick_hangup_count smallint not null default 0
    constraint rs_session_quick_hangup check (quick_hangup_count >= 0),
  add column if not exists last_call_end_reason varchar(15)
    constraint rs_session_end_reason check (last_call_end_reason in ('USER', 'ERROR', 'INTERRUPTED')),
  add column if not exists redial_status varchar(10)
    constraint rs_session_redial_status check (redial_status in ('SCHEDULED', 'CONNECTED', 'CANCELED')),
  add column if not exists redial_at timestamptz;

alter table rs_morning_session drop constraint if exists rs_session_redial_time;
alter table rs_morning_session add constraint rs_session_redial_time
  check ((redial_status is null) = (redial_at is null));

comment on column rs_morning_session.answer_count is '브리핑 통화에서 대답한 횟수(transcript 기준, 다시 건 통화와 합계). 대화 길이 준수 확인';
comment on column rs_morning_session.quick_hangup_count is '바로 끊음 횟수(첫 질문에 대답하기 전에 사용자가 직접 끊음)';
comment on column rs_morning_session.last_call_end_reason is '마지막 통화 종료 이유: USER / ERROR / INTERRUPTED';
comment on column rs_morning_session.redial_status is '다시 걸기: SCHEDULED / CONNECTED / CANCELED (NULL = 안 함, 알람마다 1회)';
comment on column rs_morning_session.redial_at is '다시 걸 시각(바로 끊은 뒤 5분)';


-- 3. 사용자 설정
alter table rs_user_setting
  add column if not exists redial_enabled boolean not null default true,
  add column if not exists redial_mode varchar(10) not null default 'OFF'
    constraint rs_setting_redial_mode check (redial_mode in ('OFF', 'PENDING_ON', 'ON')),
  add column if not exists redial_mode_changed_at timestamptz,
  add column if not exists redial_off_notice_tries smallint
    constraint rs_setting_redial_notice check (redial_off_notice_tries >= 0);

comment on column rs_user_setting.redial_enabled is '다시 걸기 사용(설정에서 끄면 FALSE, 항상 꺼짐)';
comment on column rs_user_setting.redial_mode is '다시 걸기 모드: OFF / PENDING_ON(굿나잇콜 안내 대기) / ON';
comment on column rs_user_setting.redial_mode_changed_at is '다시 걸기 모드를 마지막으로 켜거나 끈 시각(그 뒤 받은 세션 3개 동안 유지)';
comment on column rs_user_setting.redial_off_notice_tries is '해제 안내 대기 중이면 시도한 횟수(0부터), 대기 아니면 NULL';
comment on column rs_user_setting.auto_intensity is '사용하지 않음(11/30부터 말 강도는 설정값 고정). 발표 뒤 삭제 예정';


-- 4. 전략 로그
alter table rs_strategy_log add column if not exists excluded_reason text;
comment on column rs_strategy_log.excluded_reason is '학습에서 뺀 이유(대답 횟수가 계획 질문 수 ±1을 벗어남 등). 있으면 보상을 다시 매기지 않음';


-- 확인 (10줄)
select table_name, column_name, data_type from information_schema.columns
where (table_name = 'rs_morning_session' and column_name in ('answer_count', 'quick_hangup_count', 'last_call_end_reason', 'redial_status', 'redial_at'))
   or (table_name = 'rs_user_setting' and column_name in ('redial_enabled', 'redial_mode', 'redial_mode_changed_at', 'redial_off_notice_tries'))
   or (table_name = 'rs_strategy_log' and column_name = 'excluded_reason')
order by 1, 2;
