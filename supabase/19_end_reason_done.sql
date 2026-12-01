-- 통화 종료 이유 DONE 추가(12/01): 이미 01을 실행한 DB에 적용 (기존 데이터 그대로)
-- 서버 배포 전에 실행해야 한다(늦으면 DONE 저장이 CHECK에 걸린다)
--  RS_MORNING_SESSION.LAST_CALL_END_REASON
--     USER(종료 버튼·뒤로 가기) / ERROR(연결 오류) / INTERRUPTED(전화 수신 등) / DONE(순서대로 넘어가거나 끝까지 마침)
--     정상 종료를 USER로 받으면 대답이 빠진 날 바로 끊음으로 잘못 세지고 다시 걸기 1회를 써 버리므로 따로 둔다
-- 01_schema.sql에도 같은 내용이 들어 있으므로, 처음부터 만드는 DB에는 실행하지 않아도 된다


alter table rs_morning_session drop constraint if exists rs_session_end_reason;
alter table rs_morning_session add constraint rs_session_end_reason
  check (last_call_end_reason in ('USER', 'ERROR', 'INTERRUPTED', 'DONE'));

comment on column rs_morning_session.last_call_end_reason is '마지막 통화 종료 이유: USER / ERROR / INTERRUPTED / DONE(순서대로 넘어가거나 끝까지 마침)';


-- 확인 (1줄)
select conname, pg_get_constraintdef(oid) as definition
from pg_constraint
where conrelid = 'rs_morning_session'::regclass and conname = 'rs_session_end_reason';
