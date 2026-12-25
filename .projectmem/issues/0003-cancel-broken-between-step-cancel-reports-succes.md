# #0003 Cancel broken: between-step cancel reports success; native_callable tasks cannot cancel/pause

- 2026-11-09T15:49:30Z `issue`: Cancel broken: between-step cancel reports success; native_callable tasks cannot cancel/pause [core_engine.py:959]
- 2026-12-25T21:23:49Z `fix`: Fixed between-step cancel, mutex PID race, native report_cb cancel via InterruptedError, guaranteed post_callback in finally; test/test_core_audit.py passes
