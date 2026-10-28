# RTUtap - Thiết kế phần cứng (KiCad Project)

Dự án phần cứng mạch in (PCB) cho thiết bị **RTUtap** — bộ phân tích, giám sát (tap) bus RS-485 / Modbus RTU và chuyển đổi USB-RS485 tốc độ cao, hỗ trợ đo lường thời gian đáp ứng và phát hiện lỗi khung truyền phần cứng.

---

## 1. Tổng quan thiết bị

- **Vi điều khiển & FPGA:** AGM AG32VF103 (SoC đóng gói LQFP-48) tích hợp:
  - Lõi CPU 32-bit RISC-V (xung nhịp 100 MHz).
  - Khối logic khả trình FPGA nhúng (nhận diện khung truyền $t_{1.5}$ / $t_{3.5}$, tính toán CRC-16 on-the-fly, gán nhãn thời gian microsecond 40-bit cho từng byte, bộ đệm FIFO sự kiện phần cứng).
- **Giao diện máy tính:** Cổng USB Full-Speed (TinyUSB CDC, VID:PID `0xCAFE:0x4001`) truyền dữ liệu stream sự kiện hoặc làm USB-RS485 adapter.
- **Giao diện công nghiệp:** RS-485 bán song công (half-duplex) với transceiver 3.3 V (MAX3485 hoặc tương đương), hỗ trợ auto-direction và bảo vệ chống đột biến điện áp (ESD/TVS).

---

## 2. Cấu trúc thư mục

```text
hardware/rtutap/
├── rtutap.kicad_pro       # File cấu hình project KiCad (JSON format)
├── rtutap.kicad_sch       # Schematic chính (KiCad Schematic)
├── rtutap.kicad_pcb       # Layout mạch in (KiCad PCB)
├── sym-lib-table          # Bảng ánh xạ thư viện symbol dự án (${KIPRJMOD}/libs/...)
├── fp-lib-table           # Bảng ánh xạ thư viện footprint dự án (${KIPRJMOD}/libs/...)
├── libs/
│   ├── rtutap.kicad_sym   # Thư viện symbol cục bộ (AG32VF103 LQFP-48 chia 4 unit)
│   └── rtutap.pretty/     # Thư mục chứa các footprint tùy chỉnh của dự án
├── datasheets/            # Chứa datasheet linh kiện tham chiếu (AG32, MAX3485, LDO, ...)
├── production/            # Chứa file Gerber, Drill, BOM, CPL xuất xưởng
└── README.md              # Hướng dẫn thiết kế và quy tắc phần cứng
```

---

## 3. Hướng dẫn mở dự án trong KiCad

1. Cài đặt **KiCad 10** (hoặc mới hơn).
2. Khởi động KiCad, chọn **File $\to$ Open Project...** và trỏ tới file:
   ```text
   hardware/rtutap/rtutap.kicad_pro
   ```
3. Thư viện symbol `rtutap` và footprint `rtutap` đã được đăng ký cục bộ thông qua biến môi trường nội tại `${KIPRJMOD}`:
   - Symbol AG32VF103 nằm sẵn trong thư viện: `rtutap:AG32VF103_LQFP48` (gồm 4 unit: Power, Clock/Reset/Boot, Comms, GPIO/ADC).
   - Footprint liên kết mặc định: `Package_QFP:LQFP-48_7x7mm_P0.5mm`.

---

## 4. Các khối mạch dự kiến trong Schematic

### Khối 1: Vi điều khiển AG32VF103 & Tụ lọc nguồn (Decoupling)
- **Nguồn cấp:** VDD33 (chân 24, 48), VDDA (chân 9), VBAT (chân 1) nối nguồn 3.3 V.
- **Tụ lọc:**
  - Mỗi chân VDD33/VDDA cần 1 tụ gốm 100 nF (0402 hoặc 0603) đặt càng sát chân chip càng tốt + 1 tụ bulk 10 µF cho toàn chip.
  - Chân VDDA/VSSA có thêm 1 tụ 100 nF song song tụ 1 µF và lọc qua Ferrite Bead (hoặc cuộn cảm nhỏ) từ đường 3.3 V để cấp nguồn sạch cho khối ADC/PLL.
- **Reset:** Chân NRST (chân 7) nối mạch RC (pull-up 10 kΩ lên 3.3 V, tụ 100 nF xuống GND) và 1 nút nhấn xúc giác (Tactile Switch) về GND.
- **Cấu hình Boot:**
  - Chân BOOT0 (chân 44): pull-down 10 kΩ xuống GND (mặc định boot từ Flash), có test pad / jumper để chọn chế độ nạp khi cần.
  - Chân IO_BOOT1 (chân 20): pull-down 10 kΩ xuống GND.

### Khối 2: Mạch nguồn (Power Supply)
- **Đầu vào:** Nguồn 5 V từ cổng USB Type-C (VBUS).
- **Bảo vệ:** Cầu chì tự phục hồi (PTC Resettable Fuse 500 mA) và Diode chống phân cực ngược / ESD clamp.
- **Hạ áp 3.3 V:** IC ổn áp tuyến tính LDO dòng ra $\ge 500\text{ mA}$ (ví dụ ME6211, AP2112K-3.3 hoặc AMS1117-3.3).
- **Tụ lọc:** Tụ 10 µF ở đầu vào 5 V và tụ 10 µF + 100 nF ở đầu ra 3.3 V.
- **Chỉ thị nguồn:** 1 LED báo nguồn 3.3 V (kèm trở hạn dòng 1 kΩ).

### Khối 3: Mạch RS-485 Transceiver (MAX3485 3.3 V)
- **Nguồn:** Cấp 3.3 V (tuyệt đối không cấp 5 V vì chân I/O AG32 giới hạn tối đa 3.6 V).
- **Quy tắc nối tín hiệu (không nối ngược):**
  - `DI` (Driver Input - dữ liệu phát): Nối với chân TX của MCU $\to$ **MCU PIN_31 (IO_UART0_TX)**.
  - `RO` (Receiver Output - dữ liệu thu): Nối với chân RX của MCU $\to$ **MCU PIN_30 (IO_UART0_RX)**.
  - `DE` + `/RE` (Driver & Receiver Enable): Nối chung $\to$ **MCU PIN_41 (GPIO)**.
- **QUAN TRỌNG (Safety Rule):**
  - **Bắt buộc có trở pull-down $4.7\text{ k}\Omega$ từ chân PIN_41 (DE//RE) xuống GND**.
  - *Lý do:* Trong quá trình khởi động, nạp bitstream và reset chip, GPIO của AG32 mặc định có trở pull-up nội $30\dots 50\text{ k}\Omega$. Nếu không có pull-down, chân DE sẽ trôi lên mức cao ($\sim 3.3\text{ V}$) làm transceiver liên tục phát đè lên bus RS-485 trong suốt $1.64\text{ s}$ khi reset. Trở pull-down $4.7\text{ k}\Omega$ giữ điện áp DE $\le 0.47\text{ V} < V_{IL(0.8\text{ V})}$, giữ transceiver an toàn ở chế độ thu (NHẬN).
- **Đầu ra vi sai A / B (Terminal Block):**
  - Vì thiết bị này là **TAP/SNIFFER** (mắc song song vào đường bus đang chạy), mặc định **KHÔNG gắn cố định trở đầu cuối 120 Ω** (tránh làm quá tải bus; có thể bố trí jumper tùy chọn nếu cần dùng làm nút cuối bus).
  - Mạch Fail-Safe Bias (tùy chọn): trở pull-up $560\dots 680\text{ }\Omega$ lên 3.3 V trên đường A, trở pull-down $560\dots 680\text{ }\Omega$ xuống GND trên đường B.
  - Bảo vệ quá áp: Diode TVS chuyên dụng cho RS-485 (ví dụ SM712 hoặc CDSOT23-SM712).

### Khối 4: Cổng giao tiếp USB (USB-FS Native)
- Cổng USB Type-C 16-pin (chỉ dùng chức năng USB 2.0):
  - Chân CC1 và CC2 mỗi chân kéo xuống GND bằng trở $5.1\text{ k}\Omega$ (chế độ UFP / Device).
  - Chân D- nối chân **IO_USBDM (PIN_32)** qua trở nối tiếp 22 Ω.
  - Chân D+ nối chân **IO_USBDP (PIN_33)** qua trở nối tiếp 22 Ω.
  - IC bảo vệ ESD USB (ví dụ USBLC6-2SC6) đặt sát cổng USB.
  - *(Lưu ý)* Chuẩn USB-FS cần trở pull-up 1.5 kΩ trên D+ lên 3.3 V: trên PCB chừa sẵn footprint trở 1.5 kΩ dạng DNP (*Do Not Populate*) kèm jumper/test pad (xem chi tiết mục *Ghi chú pull-up USB D+*).

### Khối 5: Thạch anh ngoài (Oscillators)
- **HSE:** Thạch anh 8 MHz (hoặc 12 MHz) nối vào **OSC_IN (PIN_5)** và **OSC_OUT (PIN_6)** cùng hai tụ tải $18\dots 22\text{ pF}$.
- **LSE (tùy chọn):** Thạch anh 32.768 kHz nối vào **OSC32_IN (PIN_3)** và **OSC32_OUT (PIN_4)** cùng hai tụ tải $\sim 12\text{ pF}$.

### Khối 6: Header Debug & Giao tiếp mở rộng
- Header JTAG 2.54mm (PIN_34 JTMS, PIN_37 JTCK, PIN_38 JTDI, PIN_39 JTDO, PIN_40 JNTRST, 3.3V, GND) để nạp/debug bitstream và firmware.
- **Header UART console phụ (tùy chọn):** Do UART0 (PIN_30/31) đã dùng chuyên trách cho bus RS-485, nếu cần UART console riêng để debug thì dùng một UART khác của chip qua các chân GPIO còn trống (như PIN_21, PIN_22, PIN_25...). **Tuyệt đối không dùng chung PIN_30/31 để tránh xung đột dữ liệu RS-485**.

---

## 5. Sơ đồ kết nối / Netlist chi tiết (Chip U1: AG32VF103_LQFP48)

Bảng phân bổ chân đầy đủ dùng khi nối dây trong Schematic:

| Nhóm chức năng | Chân MCU (U1) | Tên chân Symbol | Kết nối ngoại vi / Linh kiện | Ghi chú kỹ thuật |
|---|---|---|---|---|
| **Nguồn cấp** | PIN_24 | VDD33 | Nguồn 3.3 V | Tụ gốm 100 nF đặt sát chân |
| | PIN_48 | VDD33 | Nguồn 3.3 V | Tụ gốm 100 nF đặt sát chân |
| | PIN_9 | VDDA | Nguồn 3.3 V (qua Ferrite Bead) | Lọc nguồn analog cho ADC/PLL (+ 100 nF // 1 µF) |
| | PIN_1 | VBAT | Nguồn 3.3 V | Nối thẳng 3.3 V (hoặc pin backup nếu dùng RTC) |
| | PIN_23 | VSS33 | GND | Nối thẳng mặt phẳng mass (GND plane) |
| | PIN_47 | VSS33 | GND | Nối thẳng mặt phẳng mass (GND plane) |
| | PIN_8 | VSSA | GND | Nối mass analog/digital chung qua via |
| **Reset & Boot** | PIN_7 | NRST | Mạch Reset (R 10 kΩ lên 3.3V, C 100 nF xuống GND, nút nhấn) | Tích cực mức thấp |
| | PIN_44 | BOOT0 | Trở pull-down 10 kΩ $\to$ GND (kèm jumper/pad lên 3.3V) | Mặc định mức 0 (Boot Flash) |
| | PIN_20 | IO_BOOT1 | Trở pull-down 10 kΩ $\to$ GND | Mặc định mức 0 |
| **Thạch anh (HSE/LSE)** | PIN_5 | OSC_IN | Thạch anh 8 MHz (chân 1) + tụ 22 pF $\to$ GND | Xung nhịp hệ thống chính |
| | PIN_6 | OSC_OUT | Thạch anh 8 MHz (chân 2) + tụ 22 pF $\to$ GND | |
| | PIN_3 | OSC32_IN | Thạch anh 32.768 kHz (chân 1) + tụ 12 pF $\to$ GND | (Tùy chọn) RTC clock |
| | PIN_4 | OSC32_OUT | Thạch anh 32.768 kHz (chân 2) + tụ 12 pF $\to$ GND | (Tùy chọn) RTC clock |
| **Giao tiếp RS-485** | **PIN_31** | **IO_UART0_TX** | Chân **DI** (Driver Input) của MAX3485 | MCU TX truyền ra transceiver phát lên bus |
| | **PIN_30** | **IO_UART0_RX** | Chân **RO** (Receiver Output) của MAX3485 | MCU RX nhận dữ liệu bus từ transceiver |
| | **PIN_41** | **PIN_41** (GPIO) | Chân **DE** và **/RE** của MAX3485 (nối chung) | **Bắt buộc pull-down 4.7 kΩ xuống GND** |
| **Giao tiếp USB** | PIN_32 | IO_USBDM | Trở 22 Ω $\to$ USB D- (qua USBLC6-2SC6) | USB Full-Speed native |
| | PIN_33 | IO_USBDP | Trở 22 Ω $\to$ USB D+ (qua USBLC6-2SC6) | Trở 22Ω $\to$ USB D+ (qua USBLC6-2SC6). CHỪA SẴN footprint trở 1.5kΩ từ D+ lên 3.3V, dạng DNP (Do Not Populate) + jumper/pad. |
| **Giao diện JTAG** | PIN_34 | IO_JTMS | Pin 2 Header JTAG 2.54mm | Nạp / Debug |
| | PIN_37 | IO_JTCK | Pin 3 Header JTAG 2.54mm | Nạp / Debug |
| | PIN_38 | IO_JTDI | Pin 4 Header JTAG 2.54mm | Nạp / Debug |
| | PIN_39 | IO_JTDO | Pin 5 Header JTAG 2.54mm | Nạp / Debug |
| | PIN_40 | IO_JNTRST | Pin 6 Header JTAG 2.54mm | Nạp / Debug (Reset JTAG) |
| **Chân dự phòng / LED** | PIN_21 | PIN_21 | Jumper / LED chỉ thị trạng thái | GPIO rảnh (có thể gán MODE0) |
| | PIN_22 | PIN_22 | Jumper / LED chỉ thị trạng thái | GPIO rảnh (có thể gán MODE1) |
| | PIN_25..29 | PIN_25..29 | Header mở rộng / LED activity qua trở 330Ω–1kΩ | GPIO rảnh |
| | PIN_35, 36 | PIN_35, 36 | Header mở rộng | GPIO rảnh |
| | PIN_42, 43 | PIN_42, 43 | Header mở rộng | GPIO rảnh |
| | PIN_45, 46 | PIN_45, 46 | Header mở rộng | GPIO rảnh |
| | PIN_10..19 | PA0..PA5 / ADC | Đo điện áp bus / Header analog mở rộng | Chân ADC / GPIO |

### Ghi chú pull-up USB D+
- Datasheet AG32 không nêu rõ chip có tích hợp pull-up 1.5kΩ trên D+ (chân báo kết nối USB Full-Speed) hay không.
- **Giải pháp an toàn:** Trên PCB chừa sẵn vị trí 1 trở 1.5kΩ nối từ D+ (PIN_33) lên 3.3V, để DNP (*Do Not Populate* - không hàn mặc định) kèm jumper/test pad.
- **Quy trình khi kiểm thử (bring-up):**
  - Cắm cáp USB vào máy tính khi **CHƯA** hàn trở: nếu máy tính nhận diện thiết bị USB bình thường $\to$ chip đã tích hợp sẵn pull-up nội, tiếp tục để trống (DNP).
  - Nếu máy tính **KHÔNG** nhận diện kết nối USB $\to$ hàn trở 1.5kΩ (hoặc đóng jumper) để kéo D+ lên 3.3V.
- **Lý do thiết kế:** Tránh rủi ro phải sửa dây đồng (bodge wire) hoặc làm lại PCB nếu suy đoán sai; chi phí dự phòng chỉ là 1 footprint trở + 1 jumper/pad.
- **Thông tin bổ sung từ datasheet AG32 Rev 1.0 (Mục 5.18):**
  - USBFS startup time: $t_{\text{STARTUP}} = 1\text{ µs}$.
  - Độ nhạy đầu vào vi sai: $V_{\text{DI}} = 0.2\text{ V}$.

---

## 6. Quy chuẩn thiết kế mạch in (PCB Design Rules - JLCPCB 2 Lớp)

- **Số lớp:** 2 lớp (Top Layer, Bottom Layer).
- **Độ dày phôi đồng:** 1 oz (35 µm).
- **Quy tắc Track Width & Clearance:**
  - Đường tín hiệu thường: Track width $\ge 0.2\text{ mm}$ (8 mil), Clearance $\ge 0.2\text{ mm}$ (8 mil).
  - Đường nguồn (VBUS 5V, 3V3): Track width $\ge 0.5\text{ mm} \dots 1.0\text{ mm}$.
  - Lỗ Via: Đường kính ngoài $\ge 0.6\text{ mm}$, lỗ khoan (drill) $\ge 0.3\text{ mm}$.
- **Mặt phẳng mass (GND Plane):** Phủ đồng GND kín cả lớp Top và Bottom, đục nhiều via nối mass (GND stitching) giữa 2 lớp xung quanh chip và đường cao tần.
- **Đường vi sai:**
  - Cặp vi sai RS-485 (A/B) và cặp vi sai USB (D+/D-) phải đi song song, đối xứng, cùng chiều dài và cách xa đường xung clock.

---

## 7. Các bước tiếp theo cần làm thủ công trong KiCad GUI (TODO)

1. Mở file project `hardware/rtutap/rtutap.kicad_pro` trong phần mềm KiCad.
2. Mở **Symbol Editor**, kiểm tra symbol `AG32VF103_LQFP48` trong thư viện `rtutap`.
3. Mở **Schematic Editor** (`rtutap.kicad_sch`):
   - Đặt symbol `U1` (AG32VF103) ra bản vẽ, phân bố 4 unit theo các khu vực mạch.
   - Thêm các linh kiện theo đúng **Bảng phân bổ chân / Netlist (Mục 5)**:
     - Nguồn LDO 3.3V, cổng USB-C, MAX3485 (chân 30 RX, chân 31 TX, chân 41 DE//RE + pull-down 4.7kΩ).
     - Đặt trở 120 Ω có jumper ngắt, diode bảo vệ TVS SM712 và USBLC6-2SC6.
   - Gán footprint tương ứng cho từng linh kiện.
4. Chạy công cụ kiểm tra luật điện học **ERC (Electrical Rules Check)** để đảm bảo không còn chân lơ lửng hay ngắn mạch.
5. Nhấn **Update PCB from Schematic** (`F8`) để chuyển linh kiện sang **PCB Editor** (`rtutap.kicad_pcb`).
6. Sắp xếp vị trí linh kiện (Floorplanning):
   - Cổng USB-C và Terminal RS-485 ở mép board.
   - Đặt LDO gần cổng USB.
   - Tụ decoupling đặt sát từng chân VDD của AG32.
   - Thạch anh đặt sát chân OSC_IN/OSC_OUT với đường mạch ngắn nhất.
7. Định tuyến dây mạch in (Routing) tuân thủ quy tắc JLCPCB 2 lớp (Mục 6).
8. Phủ đồng GND, chạy **DRC (Design Rules Check)** đạt 0 lỗi (0 errors, 0 unrouted).
9. Xuất file sản xuất (Gerber + Drill zip) lưu vào thư mục `production/`.
