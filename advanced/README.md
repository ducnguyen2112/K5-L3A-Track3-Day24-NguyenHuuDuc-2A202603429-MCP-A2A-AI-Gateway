# Day24 bonus: Evidence Desk

Hai bài bonus chạy trên CPU, không cần LLM/API bên ngoài. Code nằm riêng trong
advanced/, không sửa solve_case hay hạ tầng bị khóa của đề.

## Chạy demo

Chạy từ thư mục gốc repo. Cần hoàn thành bước tải dữ liệu trong README chính,
có .env local và có outputs/ + traces/trace.jsonl của chính mình.
Trên bản clone mới, chạy workflow chính qua MCP để tạo các artifact này; không
tự tạo evidence hoặc chép kết quả người khác.

Cài phần phụ thuộc bonus:

~~~powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev,advanced]"
~~~

Terminal 1, Evidence Gateway với 5% lỗi tiêm. Audit demo ghi riêng:

~~~powershell
.\.venv\Scripts\day24.exe mock-server --fault-rate 0.05 --audit advanced/runtime/agui-audit.jsonl
~~~

Terminal 2:

~~~powershell
.\.venv\Scripts\python.exe -m advanced.app
~~~

Mở:

- http://127.0.0.1:8024/review — host MCP Apps, chọn case và đánh dấu review.
- http://127.0.0.1:8024/ — AG-UI, chạy điều tra và hỏi tiếp bằng tiếng Việt hoặc Anh.

Nếu cổng 8024 bận, thêm --port 8034. Gateway dùng MCP_ENDPOINT trong .env.
Cả hai server bind 127.0.0.1; đây là demo local một người dùng.

## Bonus 1: MCP Apps

case_review.py tạo MCPServer("case-review", extensions=[Apps()]).

| Tool | Vai trò |
|---|---|
| review_case(case_id) | assessment, financial_resolution/refund_lines, responsible_parties, data_conflicts, timeline, mapping evidence → consuming agents |
| flag_case(case_id, reason_code) | visibility=["app"], append review/flags.jsonl; cặp case/reason trùng không thêm dòng |
| list_cases() | Danh sách case hoàn tất cho model |
| list_flagged() | Danh sách flag cho model |

Resource ui://case-review/review.html có MIME text/html;profile=mcp-app.
Tool trả cả structuredContent lẫn text fallback có nội dung.
case_id được kiểm bằng CASE_ID_PATTERN trước khi đọc file; reason_code dùng
pattern của đề. Ref thiếu tool_result_consumed có linked=false và được đếm.

Host local thực sự gọi server bằng MCP Client in-process để lấy resource/kết quả,
hiển thị resource trong iframe sandbox="allow-scripts", thực hiện ui/initialize,
ui/notifications/initialized, tool-input, tool-result, tools/call và size-changed.
Đây là host tối thiểu phục vụ lab, không thay thế đầy đủ một MCP host thương mại.
App có thể dùng trong host khác qua stdio:

~~~powershell
.\.venv\Scripts\python.exe -m advanced.case_review
~~~

HTML tự chứa, không CDN; render bằng textContent/DOM API; chỉ nhận postMessage
từ window.parent. Host chỉ nhận message từ iframe hiện tại, chỉ chuyển flag_case
cho case đang mở. Flags được gitignore; một tiến trình server dùng khóa thread
để bảo vệ thao tác kiểm tra và append. Không chạy nhiều worker cùng ghi flags.

## Bonus 2: AG-UI

- RunEngine dùng RunAgentInput, kiểm event bằng AG-UI SDK và encode SSE bằng EventEncoder.
- ObservingGateway bọc ResilientGateway, tạo đủ START/ARGS/END/RESULT cho từng logical call.
- AttemptSource bọc transport bên trong retry: CUSTOM mcp_attempt cho từng attempt thật,
  nên UI nhìn thấy retry, không nhầm một logical call là nhiều evidence.
- TOOL_CALL_RESULT chỉ gửi evidence_ref/domain/found; không stream payload nghiệp vụ gốc.
- ObservingTrace giữ emit()/contracts interface mà solve_case đang dùng, ghi trace riêng
  traces/agui-<uuid>.jsonl, tạo STEP có tên riêng và STATE_DELTA timeline.
- RUN_STARTED đầu tiên; đúng một RUN_FINISHED hoặc RUN_ERROR cuối cùng.
  Khi lỗi, đóng step đang mở trước RUN_ERROR, không xuất raw exception/key.
- Output cuối được validate rồi lưu trong bộ nhớ theo threadId, dùng cho chat bằng luật.
  Không tin state/output do trình duyệt gửi. Thread khác không được dùng output đó.
- Frontend tự đọc ReadableStream, parse SSE và áp dụng JSON Patch.
- Client đóng tab thì hủy producer/task; không để lần điều tra treo.
- Giới hạn 4 run đồng thời, tối đa 128 thread output trong RAM; restart server mất chat context.
  Không có đăng nhập/đa tenant hoặc lưu lịch sử vận hành bền vững.

## Kiểm thử và ảnh demo

~~~powershell
.\.venv\Scripts\python.exe -m pytest -q tests advanced/tests
.\.venv\Scripts\python.exe -m student_agent.selfcheck
.\.venv\Scripts\ruff.exe check advanced src/student_agent/workflow.py src/student_agent/investigation.py src/student_agent/selfcheck.py
~~~

14 test bonus kiểm MCP metadata/resource/text fallback, lỗi path/reason, idempotence,
unlinked evidence, lifecycle SSE, JSON Patch, retry, chat chống client sửa output,
RUN_ERROR có redact, HTTP SSE/Origin, và hủy solver khi disconnect.
Test bonus lấy fixture review từ ZIP của chính repo và tạo input mock tạm,
nên chạy được trên clone sạch sau khi cài dependencies, không cần Kaggle/server.

Ảnh và log được chụp bằng Edge headless qua Playwright, không vẽ lại giao diện:

~~~powershell
.\.venv\Scripts\python.exe -m pip install -r advanced/requirements-demo.txt
# Giữ hai server trên chạy rồi:
.\.venv\Scripts\python.exe -m advanced.browser_demo
~~~

Nếu không có Edge, cài Chromium bằng python -m playwright install chromium,
rồi chạy advanced.browser_demo --channel chromium.
Script duyệt 3 case, flag một case hai lần để kiểm idempotence, chạy tới khi
quan sát một retry thật ở fault=0.05 (tối đa 30 lần), hỏi mức hoàn tiền rồi chụp ảnh.
Đây là tìm tình huống để trình diễn, không phải thí nghiệm thống kê mới.
demo-proof.json lưu mọi lần thử của demo đó và SHA-256 các artifact chính trước/sau.

| Evidence | Nội dung |
|---|---|
| [review-021.png](evidence/review-021.png) | Case có xung đột nguồn, refund 14.10 BRL |
| [review-022.png](evidence/review-022.png) | Case multi-seller, refund 32.65 BRL |
| [review-007.png](evidence/review-007.png) | Thiếu bằng chứng, flag LOW_CONFIDENCE |
| [agui-live-retry-chat.png](evidence/agui-live-retry-chat.png) | Timeline có retry thật, output và chat |
| [agui-events.jsonl](evidence/agui-events.jsonl) | Event của điều tra và follow-up được chụp |
| [demo-proof.json](evidence/demo-proof.json) | Số lần demo, trạng thái, invariant artifact và browser errors |

Các ảnh chụp ngày 11/12/2026; phần bắt buộc đã có commit riêng ngày 10/12.
Việc tính điểm bonus sau hạn gốc phụ thuộc gia hạn/thông báo của coach.

Tham khảo: [đề MCP Apps](../docs/advanced/01-mcp-apps.md),
[đề AG-UI](../docs/advanced/02-ag-ui.md),
[MCP Apps specification/SDK](https://github.com/modelcontextprotocol/ext-apps),
[AG-UI events](https://docs.ag-ui.com/concepts/events).
