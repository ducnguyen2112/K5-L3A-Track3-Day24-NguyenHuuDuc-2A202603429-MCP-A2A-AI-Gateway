# Báo cáo Day 24 · Track 3 · Nguyễn Hữu Đức · 2A202603429

Fork: https://github.com/ducnguyen2112/K5-L3A-Track3-Day24-NguyenHuuDuc-2A202603429-MCP-A2A-AI-Gateway

## 0. Dự đoán (ghi trước thí nghiệm)

Commit dự đoán: commit đầu tiên thêm tệp báo cáo này, tra bằng `git log --diff-filter=A -- report/individual/2A202603429_NguyenHuuDuc.md`.

| Điều kiện | Dự đoán retries | Dự đoán fallback_cases | Cơ chế |
|---|---:|---:|---|
| fault=0 | 0 | 0 | Không có lỗi tiêm; đơn không tồn tại là evidence vắng mặt, không phải lỗi gateway. |
| fault=0.05 | 15–60 | 0–1 | Mỗi lời gọi tối đa 3 attempt; xác suất cả ba đều lỗi là 0.05³. |
| fault=0.2 | 80–250 | 1–8 | Retry hữu hạn; xác suất thất bại mỗi lời gọi là 0.2³; một case cần nhiều lời gọi. |

Các khoảng trên giả định khoảng 350–800 lời gọi cho 100 case; số lời gọi thực tế phụ thuộc routing và evidence. Retry kỳ vọng mỗi lời gọi khoảng p+p²; một case dừng khi tool bắt buộc hết attempt. Không thay đổi dự đoán sau khi có kết quả.

## 1. Thí nghiệm độ bền

Số liệu lấy nguyên từ results/runs.csv, 100 case/điều kiện, retry mặc định tối đa 3 attempt. Commit dự đoán: `e2b1492`. Không chạy lại các điều kiện fault để chọn kết quả. Lần dev đầu phục vụ triển khai; sau đó bổ sung verifier kiểm entity/schema trước ba thí nghiệm. Ba thí nghiệm và lần final đầu dùng SHA CRLF 916578579773. Trước khi push, chuẩn hóa workflow.py sang LF để khớp byte lưu trong Git (SHA 2dfa283480de), rồi chạy lại final và đóng gói lại. Chỉ thay đổi xuống dòng, không thay logic; lần final mới giống toàn bộ kết luận/tiền/entity của 100 case cũ, chỉ khác evidence ref do khởi động lại server. Giữ nguyên mọi số đo cũ, không chạy lại fault.

| note | workflow_sha | requests | server_calls | retries | failures | fallback_cases |
|---|---|---:|---:|---:|---:|---:|
| fault=0 | 916578579773 | 385 | 385 | 0 | 0 | 0 |
| fault=0.05 | 916578579773 | 385 | 406 | 21 | 0 | 0 |
| fault=0.2 | 916578579773 | 381 | 462 | 81 | 2 | 2 |
| final | 916578579773 | 385 | 385 | 0 | 0 | 0 |
| final | 2dfa283480de | 385 | 385 | 0 | 0 | 0 |

Ở fault=0.05, 21 retry che được lỗi tiêm mà không có lời gọi thất bại cuối cùng, 0/100 case fallback. Ở fault=0.2, có 81 retry, 2 failure transient và 2/100 case fallback: L3A_MOCK_075 và L3A_MOCK_076, đều do get_payments lỗi 503 ở cả 3 attempt. Hai case này ra insufficient_evidence, confidence 0.2, refund 0 thay vì đoán tiền. 9 case thiếu dữ liệu đơn hàng trong lần final là kết luận nghiệp vụ từ found=false, không phải fallback do lỗi gateway.

server_calls trừ requests lần lượt là 0, 21, 81 tại fault=0, 0.05, 0.2; đúng bằng retries vì cả ba lần không có cache hit. fault=0.2 chỉ có 381 requests so với 385 ở fault=0 vì hai case dừng sớm, bỏ qua các truy vấn còn lại. Không dùng chỉ số requests thấp hơn để kết luận hiệu quả cao hơn. Việc không có cache hit chỉ thể hiện workflow này không gọi trùng; khả năng dedup được kiểm riêng trong simulate.

Dự đoán retries/fallback của cả ba điều kiện đều nằm trong khoảng đã ghi ở mục 0: 0/0, 21/0, 81/2. Với 385 logical calls nếu không dừng sớm, mô hình độc lập cho retry kỳ vọng khoảng 20.21 ở p=0.05 và 92.4 ở p=0.2; số đo thực tế 21 và 81 có dao động ngẫu nhiên và lần p=0.2 chỉ thực hiện 381 logical calls. Xác suất p³ là theo lời gọi, không phải theo case. Một lần đo/mức lỗi chưa đủ ước lượng độ tin cậy dài hạn hay khoảng tin cậy.

Đã khởi động lại server không lỗi rồi chạy final: 385 requests, 385 server_calls, 0 retry/failure/fallback. Output cuối có 100 case, 1652 trace events, 11 loại vấn đề; schema và provenance được kiểm bằng validate/package/verify. Chưa có điểm scorer riêng nên không tuyên bố độ chính xác nghiệp vụ 100%.

## 2. Naive so với resilient

Kết quả thực tế từ day24 simulate (giả lập offline có sẵn, không phải số đo 100 case):

| Scenario | Naive | Calls naive | Resilient | Calls resilient | Retry | Dedup | LLM |
|---|---|---:|---|---:|---:|---:|---|
| happy_path | OK | 4 | OK | 4 | 0 | 0 | — |
| transient_timeout | CRASH | 2 | OK | 3 | 1 | 0 | — |
| server_503_twice | CRASH | 1 | OK | 4 | 2 | 0 | — |
| hung_call | OK | 2 | OK | 3 | 1 | 0 | — |
| full_outage | CRASH | 2 | FALLBACK | 4 | 2 | 0 | — |
| not_found | CRASH | 1 | FALLBACK | 1 | 0 | 0 | — |
| bad_response | CRASH | 2 | FALLBACK | 2 | 0 | 0 | — |
| duplicate_calls | OK | 5 | OK | 2 | 0 | 3 | — |
| llm_primary_down | CRASH | 1 | OK | 1 | 0 | 0 | secondary |
| llm_bad_json | CRASH | 1 | OK | 1 | 0 | 0 | secondary |
| llm_all_down | CRASH | 1 | FALLBACK | 1 | 0 | 0 | rule_fallback |

Trong duplicate_calls, resilient giảm server calls từ 5 xuống 2, dedup=3 nhờ cache và gộp in-flight theo idempotency_key(case_id, tool, args). Trong server_503_twice, naive crash ngay call đầu, resilient hoàn tất sau 2 retry, tổng 4 calls của kịch bản. Trong full_outage, retry hữu hạn vẫn không lấy được evidence nên FALLBACK thay vì đưa kết luận khẳng định. hung_call có số calls tăng 2→3 do timeout rồi retry; không có số đo latency trong bảng này nên không kết luận định lượng về thời gian.

65 test có sẵn đã PASS; 18 selfcheck bổ sung đã PASS. Selfcheck kiểm biên ngày lịch/giờ bàn giao, shipping limit muộn nhất, tiền Decimal, duplicate/split/overcharge, identity mismatch, refund pending/failed/overdue, retry hữu hạn và verifier từ chối entity/tiền sai. Ruff PASS cho ba module thêm/sửa. Không sửa tests, contracts hoặc hạ tầng bị khóa của đề.

## 3. Phân tích 3 case

Các ref dưới đây lấy từ outputs và trace của lần final, không lấy từ lần thí nghiệm bị lỗi. Specialist ghi consumed/handoff cho các ref; verifier không gọi tool.

### 3.1 L3A_MOCK_007: insufficient_evidence

Khách nói đã trả tiền nhưng không nghe phản hồi. Order agent gọi get_order và nhận found=false; ref `ev_MOCK_KQRB9tMety5D5ke0oXWJ4KA0CoMaaIM5`. Không có đơn để kiểm capture hay trách nhiệm, không dùng số tiền/lời khai làm sự thật. Kết luận insufficient_evidence, needs_investigation, confidence 0.2, refund 0 BRL, party unknown, ESCALATE_TO_MANUAL_REVIEW. Đây là evidence của sự vắng mặt, không đủ cơ sở kết luận unsupported_claim.

### 3.2 L3A_MOCK_021: hai nguồn ngày giao lệch nhau

Khách nói trễ 22 ngày. Order ghi ngày giao 2018-01-08 17:35:24, shipment ghi 2018-01-09 19:35:24; ngày hẹn 2017-12-18. Policy data_sources chọn shipment, vì vậy trễ 22 ngày lịch. Bàn giao 2017-11-29 18:59:01 trước shipping limit 2017-12-04 03:31:44 nên trách nhiệm logistics_provider, carrier_loggi; không suy seller sai chỉ vì khách nhận muộn. Policy late_delivery bồi hoàn freight 14.10 BRL, không hoàn toàn bộ tiền hàng.

| Agent/tool | Evidence ref |
|---|---|
| order-agent / get_order | `ev_MOCK_CE55MfGSQYhVI9AHbBfngb9r1xVJxUo9` |
| shipment-agent / get_shipment | `ev_MOCK_ebjdahqLEdMQaOTMUrawqV2u7a-XGLGz` |
| policy-agent / get_policy(data_sources) | `ev_MOCK_tWm2dNRC5vzKEY-1jMfQtacOcNYxE6HS` |
| policy-agent / get_policy(late_delivery) | `ev_MOCK_X3_wAUXffS-T_in3aSQK9069-snW7OIh` |
| order-agent / get_order_items | `ev_MOCK_WO5513J3gZ_pRmu2b1tphscpzrPTKOM8` |

Kết luận late_delivery_logistics, action_required, confidence 0.95, refund 14.10 BRL; data_conflicts chọn shipment với PREFER_CARRIER_TRACKING. 0.95 là quy ước dựa trên bằng chứng và policy trong lab, chưa được hiệu chuẩn.

### 3.3 L3A_MOCK_022: chưa chắc quy trách nhiệm tới seller cụ thể

Khách nói trễ 11 ngày nhưng shipment giao 2017-05-18 18:30:02 so với hẹn 2017-05-12, tức 6 ngày lịch. Order ghi 2017-05-17 09:30:02; đã ghi conflict và dùng shipment. Bàn giao 2017-05-04 11:36:47 sau shipping limit muộn nhất 2017-04-26 21:01:54 nên late_delivery_seller theo policy; hoàn phí ship 19.21 + 13.44 = 32.65 BRL.

| Agent/tool | Evidence ref |
|---|---|
| order-agent / get_order | `ev_MOCK_iFVuET3d2vm9w7UXhTmXijJIPsbNZZlk` |
| shipment-agent / get_shipment | `ev_MOCK_1LMAQXLUSnSQuY0tUMxGkYDp8foa2CsY` |
| policy-agent / get_policy(data_sources) | `ev_MOCK_8kLso1k3dejEK49oo_UCILrW7AivhAFw` |
| policy-agent / get_policy(late_delivery) | `ev_MOCK_b3gmMz5ifUdlBXM1egNntb3t1nslESV3` |
| order-agent / get_order_items | `ev_MOCK_oqYFBZG1j0Ha0c0jCZ70neJ-X1RGy76G` |
| order-agent / get_seller, seller thứ nhất | `ev_MOCK_VJg0BhPoZ-3cRXpblFh-8MLg2rnAQO1x` |
| order-agent / get_seller, seller thứ hai | `ev_MOCK_7NU0AkoVrSYiql_a4jKcmwsyo06C2Fbq` |

Kết luận action_required, confidence 0.95 cho nhãn late_delivery_seller. Điểm chưa chắc: đơn có 2 seller và chỉ có 1 mốc bàn giao cấp đơn, chưa có tracking theo seller/item. affected_entities giữ cả 2 seller_ids nhưng responsible_parties để party_type=seller, party_id=null để không tự chỉ đích danh một seller. Confidence này không diễn đạt được bất định ở cấp party_id; cải tiến cần evidence bàn giao riêng từng kiện và confidence theo từng claim. Chưa có scorer/đánh giá thủ công độc lập để khẳng định nhánh này được chấm đúng hoàn toàn.


## 4. Giới hạn

| Phần mô phỏng | Hệ quả |
|---|---|
| Olist 2016–2018, có tình huống thanh toán/refund sinh thêm | Không suy ra tần suất sự cố hay mức bồi hoàn của sàn hiện tại. |
| Lời khiếu nại tiếng Anh sinh theo mẫu | Routing bằng từ khóa chưa được đánh giá trên lời khách thật, đa ngôn ngữ. |
| Gateway local và lỗi tiêm ngẫu nhiên | Không đo được mất mạng kéo dài, sự cố tương quan giữa dịch vụ hoặc tải vận hành. |
| Scorer đối chiếu đáp án có sẵn | Schema và provenance hợp lệ không đồng nghĩa kết luận đúng nghiệp vụ; cần đánh giá độc lập. |

## 5. Ghi nhận hỗ trợ

Codex hỗ trợ đọc yêu cầu, viết code, thiết kế, chạy kiểm thử và tổng hợp số đo; đồng thời viết hai bonus, test protocol, host local và script chụp demo bằng Edge. Tài liệu sử dụng: README.md, RULES.md, RUBRIC.md, SUBMISSION.md, docs/GUIDE.md, docs/mock-server.md, docs/resilience.md, hai đề trong docs/advanced/, schema công khai trong contracts/, tài liệu MCP Apps/AG-UI và API của SDK đã cài. Không có trao đổi với người khác trong phiên làm bài này. Người nộp cần tự đọc, hiểu và giải thích được code theo yêu cầu của coach.

## 6. Bonus: MCP Apps và AG-UI

Hoàn thành code hai bài trong [advanced/](../../advanced/README.md), tách khỏi workflow và artifact phần bắt buộc. Thực hiện ngày 11/12/2026; không tuyên bố coach đã gia hạn hoặc đã chấm +10 điểm.

### 6.1 MCP Apps: case-review và host local

Server có review_case, flag_case, list_cases và list_flagged. review_case gắn resource ui://case-review/review.html (MIME text/html;profile=mcp-app), trả cả structuredContent và text fallback. flag_case có visibility=["app"]; case_id dùng CASE_ID_PATTERN, reason_code theo regex của đề, file flag ghi riêng trong review/flags.jsonl. Cặp case/reason trùng chỉ có một dòng.

UI hiển thị assessment, refund/refund_lines, responsible_parties, data_conflicts, timeline và từng evidence_ref với agent tiêu thụ nó. Ref không có tool_result_consumed được hiển thị là unlinked. Host local ở /review lấy resource/tool qua MCP Client in-process, hiển thị iframe sandbox, thực hiện handshake JSON-RPC postMessage và chuyển lời gọi flag từ app. Không gọi Evidence Gateway từ server review.

Demo đã duyệt L3A_MOCK_021, L3A_MOCK_022 và L3A_MOCK_007. Case 007 được đánh dấu LOW_CONFIDENCE; gọi lại không tạo flag thứ hai. HTML không CDN, chỉ nhận message từ parent, render bằng textContent.

![Review case có xung đột nguồn](../../advanced/evidence/review-021.png)

![Review case nhiều seller](../../advanced/evidence/review-022.png)

![Case thiếu bằng chứng và flag idempotent](../../advanced/evidence/review-007.png)

### 6.2 AG-UI: timeline trực tiếp và chat

Backend nhận RunAgentInput và stream SSE chuẩn bằng AG-UI SDK. ObservingGateway/ObservingTrace bọc nguyên solve_case; AttemptSource quan sát transport bên trong ResilientGateway để hiển thị retry thật. TOOL_CALL_RESULT chỉ gửi evidence_ref/domain/found. Trace demo dùng traces/agui-<uuid>.jsonl; audit demo ghi advanced/runtime/agui-audit.jsonl. Không sửa hoặc ghi đè trace/audit nộp chính.

STATE_SNAPSHOT khởi tạo state; STATE_DELTA thêm timeline và thay output/status. Mỗi run có RUN_STARTED đầu tiên và đúng một RUN_FINISHED hoặc RUN_ERROR cuối. Lỗi đóng step còn mở và redact thông báo; đóng tab hủy task.

Bộ ảnh cuối được chụp bằng Edge/Playwright lúc 17:07:08 ngày 11/12/2026 (UTC+7). Với server fault=0.05, lần điều tra được chụp xử lý L3A_MOCK_022 với 7 logical tool calls, 1 retry thật, 27 workflow events và kết thúc done/RUN_FINISHED. Kết quả hoàn 32.65 BRL. Chat cùng thread hỏi “Hoàn bao nhiêu?” và trả “Recommended refund: 32.65 BRL.” từ output đã validate trong RAM; không đọc client-supplied output hoặc gọi LLM.

Đã chạy lại script browser khi sửa lỗi chụp iframe của Edge; bộ evidence cuối ghi một lần thử điều tra, có retry và hoàn tất. Đây là tìm tình huống để trình diễn, không phải phép đo độ bền mới hoặc ước lượng tỷ lệ lỗi. Các lần fault của phần bắt buộc trong runs.csv không đổi.

![Timeline có retry thật và chat từ output](../../advanced/evidence/agui-live-retry-chat.png)

Log gốc: [agui-events.jsonl](../../advanced/evidence/agui-events.jsonl).
Manifest: [demo-proof.json](../../advanced/evidence/demo-proof.json).
Manifest lưu SHA-256 trước/sau 104 artifact chính (100 output, ZIP, runs.csv, trace và workflow.py): tất cả không đổi. Browser không có pageerror; kiểm tra màn hình 390px không bị tràn ngang ở giao diện AG-UI.

### 6.3 Kiểm thử, tái lập và giới hạn

- 65 test của đề + 14 test bonus = 79 PASS; thêm 18 selfcheck PASS, tổng 97 kiểm tra.
- Test MCP Client in-process kiểm metadata, HTML MIME, text fallback, invalid path/reason, idempotence và unlinked evidence.
- Test AG-UI kiểm thứ tự tool/text/step/run, dựng state từ JSON Patch, retry quan sát được, chat không tin state của client, solver lỗi thành terminal RUN_ERROR, HTTP SSE/Origin và disconnect hủy solver.
- Ruff PASS cho code bonus và các module giải bài. day24 verify vẫn PASS 9/9.
- Lệnh cài đặt, chạy hai server, mở UI, test và chụp lại demo nằm trong advanced/README.md.

Môi trường bonus: Python 3.12.7, mcp 2.3.0, ag-ui-protocol 1.0.0, starlette 1.10.0, uvicorn 0.56.0, playwright 1.66.0; browser channel msedge. Không dùng LLM runtime. Host Apps là host tối thiểu tự xây, chưa kiểm tra trên mọi host bên ngoài. Demo local một người dùng, không có auth đa tenant; flags hỗ trợ một server process; tối đa 4 run đồng thời và 128 output thread trong RAM, restart mất chat context. Việc tính điểm bonus sau hạn gốc phụ thuộc thông báo/gia hạn của coach.
