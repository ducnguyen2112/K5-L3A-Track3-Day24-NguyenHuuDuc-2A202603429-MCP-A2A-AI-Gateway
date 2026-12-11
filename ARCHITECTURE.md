# Architecture Record · Day 24 · Nguyễn Hữu Đức · 2A202603429

## 1. System overview

CLI → solve_case (coordinator) → order/payment/shipment/refund/policy specialists → bundle evidence của case → verifier → output/trace. Các vai trò là hàm Python trong một tiến trình, dùng luật xác định, không phải LLM tự trị hoặc các tiến trình độc lập.

Thứ tự: xác định đơn và khách → kiểm refund hiện có → canceled/unavailable đã capture → payment complaint → shipment complaint → điều tra thủ công. Refund đã có được ưu tiên để tránh hoàn tiền hai lần. Lời khách chỉ định tuyến, không quyết định tiền hay mức trễ. Không định tuyến theo số thứ tự case.

## 2. Agent ownership

| Actor | Input | Quyền và trách nhiệm | Handoff |
|---|---|---|---|
| Coordinator | Case và lời khiếu nại | Giao task, chọn hàm miền, lắp draft; không gọi raw MCP | case_id, tool, args |
| Order/item | order_id thuộc case | get_order, get_order_items, get_seller; get_customer/get_product được dành cho vai trò này nhưng hiện không cần gọi | Trạng thái, định danh, item/seller, tiền hàng/phí |
| Payment | order_id, item totals | Chỉ get_payments; kiểm captured, authorization và số tiền | Duplicate trước overcharge; split khi tổng khớp |
| Shipment | Order, item shipping limits | Chỉ get_shipment; ngày giao theo ngày lịch, bàn giao theo timestamp đầy đủ | Trễ do seller/logistics hoặc bác lời khai |
| Refund | order_id, received_at | Chỉ get_refunds; kiểm status, amount, requested_at, expected_by | Pending trong SLA không hoàn mới; failed reissue amount |
| Policy | topic | Chỉ get_policy; lấy refund/payments/late_delivery/refund_sla/data_sources | policy_decided và ref |
| Verifier | Draft và bundle evidence | Không gọi tool, không đọc dữ liệu bên ngoài bundle | PASS hoặc insufficient_evidence |

investigation.OWNERS ánh xạ tool sang actor. Mọi lời gọi workflow qua Investigation.fetch. Các hàm payment_case, refund_case, shipment_case áp luật miền; conclude lắp output và chuyển verifier.

## 3. Giao tiếp giữa các agent

Envelope gồm case_id, actor, target, tool_name, decision_code, evidence_refs. Mỗi fetch emit task_assigned → tool_result_consumed → handoff(EVIDENCE_READY). Handoff trả dữ liệu nguồn và ref; hàm miền nhận bundle và áp policy. Trace chỉ ghi sự kiện quan sát được, không ghi prompt, nội dung suy luận riêng hay lời khách.

Khi hết retry, specialist ghi handoff(SOURCE_UNREACHABLE), raise GatewayError; CLI tạo fallback và tiếp tục case kế tiếp. Không tự giao lại vô hạn. Concurrency = 1 case và 1 MCP call tại một thời điểm; mỗi attempt timeout 60s, tối đa 3 attempt.

## 4. Evidence lifecycle

Đã chạy day24 mcp-tools để khám phá 9 tool; CLI cũng khám phá trước mỗi run. EvidenceGateway validate evidence envelope theo contract. ResilientGateway cache theo (case_id, tool, args). Investigation.fetch giữ nguyên ref server cấp, ghi consumed, lưu payload trong bộ nhớ riêng của case. Mọi ref được trích xuất từ bundle, không tự sinh. CLI forget_case khi xong.

Order_id/customer_id phải khớp input. Entity IDs lấy từ evidence. Verifier thu ID hợp lệ từ các payload để đối chiếu affected_entities, party_id và refund entity. Decimal half-up 0.01 BRL dùng cho tính tiền. Không có seller thì không đoán ID; items rỗng vẫn là evidence.

Code giải bài không đọc trực tiếp file dữ liệu/audit của server. Package và verify đối chiếu audit để chứng minh ref thuộc key và case; runtime verifier không thay thế được kiểm provenance đó. Case có nhiều đơn hoặc không có đơn được chuyển điều tra thay vì chọn tùy ý.

## 5. Failure policy

| Failure | Retry | Kết quả | Trace/code |
|---|---|---|---|
| MCP timeout/5xx/429 | 3 attempt tổng cộng, backoff 0.5s/1s + jitter ±25%, timeout 60s/attempt | CLI fallback, confidence 0.2, refund 0 | SOURCE_UNREACHABLE → FALLBACK_TOOL_TRANSIENT |
| Gateway not_found error | Không; cache âm | CLI fallback | FALLBACK_TOOL_NOT_FOUND |
| Evidence found=false | Không phải lỗi gateway | Giữ ref vắng mặt, needs_investigation | ORDER_NOT_FOUND / SHIPMENT_NOT_FOUND |
| Evidence sai contract | Không | CLI fallback | FALLBACK_TOOL_INVALID_RESPONSE |
| Source conflict | Không | Hỏi data_sources, chọn shipment theo policy, ghi hai nguồn | APPLY_DATA_SOURCES / PREFER_CARRIER_TRACKING |
| Entity sai, thiếu policy, refund ngoài SLA được mô tả | Không | insufficient_evidence, không đoán luật mới | Cause code tương ứng trong output |
| Draft sai tiền/entity/ref/status/schema | Không | Verifier hạ cấp | VERIFICATION_FAILED |

Giữ nguyên cấu hình retry của đề. Chuỗi lỗi thực tế: 503 service unavailable, try again; TRANSIENT_MARKERS đã nhận diện. Workflow không dùng LLM hoặc API bên ngoài. day24 simulate vẫn kiểm LLM failover/rule fallback của hạ tầng sẵn có.

## 6. Verification invariants

- Schema và case_id hợp lệ; confidence trong [0,1].
- Ref là tập con của evidence đã nhận trong case; mỗi ref có consumed. Kết luận dứt khoát phải có evidence.
- Affected entity, party_id và refund entity tồn tại trong bundle; không suy ra seller khi items rỗng.
- Tổng refund_lines bằng recommended_refund_brl; amount không âm, làm tròn 2 chữ số.
- no_action có refund 0; action_required có action.
- insufficient_evidence có needs_investigation, confidence ≤0.3 và refund 0. Nhánh đủ bằng chứng dùng confidence 0.95.
- Shipment được chọn khi nguồn mâu thuẫn chỉ sau khi đọc data_sources; giao trễ theo ngày, bàn giao theo cả giờ.

Confidence 0.95 là quy ước, chưa hiệu chuẩn trên tập độc lập. Verifier kiểm sự nhất quán, không chứng minh kết luận đúng nghiệp vụ ngoài bộ policy. Với multi-seller, affected_entities giữ toàn bộ seller_ids; responsible_parties có party_type=seller và party_id=null nếu không thể quy cho một seller cụ thể.

## 7. Reproducibility

Windows PowerShell, CPU, Python 3.12.7, .venv riêng. Phiên đo dùng mcp 2.3.0, httpx2 2.18.1, jsonschema 4.26.0, python-dotenv 1.2.4, pytest 8.4.2, ruff 0.17.6, kaggle 2.2.5. pyproject.toml dùng khoảng phiên bản của đề, không có lockfile; các phiên bản trên ghi lại môi trường đo. Không sửa dependency/hạ tầng của đề.

Course release v2 được kiểm SHA-256 theo script gốc. Olist tải công khai từ Kaggle; day24 build-world kiểm digest chuẩn, có 91 đơn và 100 case. Key local bắt đầu MSSV trong .env bị gitignore, không ghi key vào báo cáo/commit. Commit dự đoán e2b1492 có trước lần fault đầu tiên.

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m student_agent.selfcheck
.\.venv\Scripts\ruff.exe check src/student_agent/workflow.py src/student_agent/investigation.py src/student_agent/selfcheck.py
# Terminal riêng; khởi động lại lần lượt ở 0, 0.05, 0.2:
.\.venv\Scripts\day24.exe mock-server --fault-rate 0.05
.\.venv\Scripts\day24.exe run --note "fault=0.05"
.\.venv\Scripts\day24.exe simulate
# Khởi động lại mock-server không lỗi, rồi:
.\.venv\Scripts\day24.exe run --note "final"
.\.venv\Scripts\day24.exe validate
.\.venv\Scripts\day24.exe package
.\.venv\Scripts\day24.exe verify --mssv 2A202603429
```

Các luật không ngẫu nhiên; server fault, jitter và ref IDs không cố định seed nên retry/fallback có thể thay đổi. Không chạy lại để chọn số đẹp. runs.csv giữ mọi run, workflow SHA và note. Selfcheck chứa 18 kiểm tra bằng fixture tổng hợp, chỉ ghi trace vào thư mục tạm, không ghi artifacts nộp và không sửa tests/ của đề. Các lần dev phục vụ phát triển; fault đo độ bền; final là kết quả đóng gói.

### Kiểm tra trước khi push

`workflow_sha` của đề băm byte thô, nên CRLF và LF tạo hai SHA khác nhau dù code giống nhau. Ba thí nghiệm và final đầu dùng CRLF (`916578579773`). Trước push đã chuẩn hóa workflow.py sang đúng LF lưu trong Git (`2dfa283480de`), chạy lại final không lỗi, đối chiếu 100 output giữ nguyên kết luận/tiền/entity và tạo lại ZIP. Giữ nguyên lịch sử số đo, cập nhật report sang ref của lần final mới. Không sửa results.py hoặc .gitattributes.

Repo local đặt `core.autocrlf=input`. Để tái lập cùng byte/SHA khi clone trên Windows, dùng:

```powershell
git -c core.autocrlf=false clone https://github.com/ducnguyen2112/K5-L3A-Track3-Day24-NguyenHuuDuc-2A202603429-MCP-A2A-AI-Gateway.git
```

GitHub API không xác thực đã xác nhận fork public trước khi push. LMS vẫn cần người học tự nộp link fork theo SUBMISSION.md.

## Phần mở rộng bonus (11/12/2026)

Code trong `advanced/`, hướng dẫn tại [advanced/README.md](advanced/README.md). Không sửa workflow, gateway, CLI hay artifact nộp chính để thêm bonus.

`case_review.py` là server MCP Apps riêng: chỉ đọc output/trace; `review_case` trả bundle review, timeline và evidence→consuming agents. Resource HTML tự chứa chạy trong iframe sandbox, giao tiếp JSON-RPC bằng postMessage. Host local `app.py` lấy tool/resource qua MCP Client in-process. `flag_case` chỉ được quảng bá cho app, kiểm case/reason, ghi idempotent vào `review/flags.jsonl`; một server process dùng khóa thread khi append. Text fallback phục vụ host không hỗ trợ Apps. Không gọi Evidence Gateway từ review server.

AG-UI dùng `RunEngine` → `ObservingGateway(ResilientGateway(AttemptSource(raw MCP)))` và `ObservingTrace`. Wrapper ngoài ghi lifecycle logical tool call; wrapper trong ghi attempt thật bằng CUSTOM mcp_attempt, nên retry được nhìn thấy mà không nhân đôi evidence. Trace chỉ ghi vào `traces/agui-<uuid>.jsonl`. SSE được validate bằng AG-UI SDK, frontend tự parse SSE/áp JSON Patch; cuối stream chỉ có RUN_FINISHED hoặc RUN_ERROR. Lỗi được redact; disconnect hủy producer. Không stream payload gốc của tool, prompt, key hoặc dữ liệu khách đầy đủ.

Chat dùng output đã validate trong RAM theo threadId, không tin client state. Đây là bộ luật tra cứu refund/responsibility/evidence, không dùng LLM. Server local một người dùng, tối đa 4 run đồng thời/128 output thread; restart mất chat context. Không phải hệ thống đa tenant có đăng nhập hay lịch sử bền vững.

14 test bonus nằm trong `advanced/tests/`, bổ sung cho 65 test có sẵn và 18 selfcheck. Demo Edge/Playwright duyệt ba case, kiểm flag trùng, quan sát retry thật ở fault=0.05 và hỏi tiếp. Ảnh/log/manifest tại `advanced/evidence/`; manifest kiểm SHA-256 104 artifact chính trước/sau demo để chứng minh bonus không thay đổi chúng. Bonus làm ngày 11/12, việc tính điểm theo gia hạn/thông báo của coach.
