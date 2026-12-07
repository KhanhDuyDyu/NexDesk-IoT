/*
 * NexDesk IoT - ESP32 (30-pin) Wi-Fi + UDP Auto-Discovery + USB Bridge
 * Board Arduino IDE: ESP32 Dev Module (dung san WiFi.h, WiFiUdp.h, HTTPClient.h)
 *
 * Noi day voi STM32F401RE (Nucleo-64):
 *   ESP32 GPIO17 (TX2) ---> STM32 PA10 (USART1_RX / D2)
 *   ESP32 GPIO16 (RX2) <--- STM32 PA9  (USART1_TX / D8)
 *   ESP32 GND          ---- STM32 GND
 */

#include <WiFi.h>
#include <WiFiUdp.h>
#include <HTTPClient.h>

const char* WIFI_SSID = "YOUR_WIFI_SSID";
const char* WIFI_PASS = "YOUR_WIFI_PASSWORD";
String      agentHost = "192.168.x.x";
int         agentPort = 8765;

#define UART_STM_RX      16
#define UART_STM_TX      17
#define LED_BUILTIN_PIN  2
#define DISCOVERY_PORT   42100
#define MUSIC_UDP_PORT   42101

WiFiUDP udp;
WiFiUDP udpMusic;
unsigned long lastSyncMs     = 0;
unsigned long lastDiscoverMs = 0;
unsigned long lastVuRxMs     = 0;
const unsigned long SYNC_INTERVAL_MS       = 1200;
const unsigned long SYNC_MUSIC_INTERVAL_MS = 3200;
int failStreak = 0;

String stmLineBuf = "";
String usbLineBuf = "";

bool discoverAgentOverUdp() {
  if (WiFi.status() != WL_CONNECTED) return false;
  Serial.println("[ESP32] Dang tu tim IP NexDesk Agent qua UDP 42100...");

  udp.begin(DISCOVERY_PORT + 1);
  udp.beginPacket(IPAddress(255, 255, 255, 255), DISCOVERY_PORT);
  udp.print("NEXDESK_DISCOVER");
  udp.endPacket();

  unsigned long start = millis();
  while (millis() - start < 1200) {
    int pktSize = udp.parsePacket();
    if (pktSize > 0) {
      char buf[96];
      int n = udp.read(buf, sizeof(buf) - 1);
      if (n > 0) {
        buf[n] = '\0';
        String reply = String(buf);
        reply.trim();
        if (reply.startsWith("NEXDESK_AGENT|")) {
          int p1 = reply.indexOf('|');
          int p2 = reply.indexOf('|', p1 + 1);
          if (p1 > 0 && p2 > p1) {
            agentHost = reply.substring(p1 + 1, p2);
            agentPort = reply.substring(p2 + 1).toInt();
            if (agentPort <= 0) agentPort = 8765;
            Serial.printf("[ESP32] Tim thay Agent tai: http://%s:%d\n",
                          agentHost.c_str(), agentPort);
            udp.stop();
            failStreak = 0;
            return true;
          }
        }
      }
    }
    delay(20);
  }
  udp.stop();
  return false;
}

void sendFrameToAgent(const String& frame) {
  Serial.println(frame);

  if (WiFi.status() != WL_CONNECTED) return;

  HTTPClient http;
  String url = "http://" + agentHost + ":" + String(agentPort) + "/api/mcu/uart";
  http.begin(url);
  http.addHeader("Content-Type", "text/plain");
  http.setTimeout(800);

  int code = http.POST(frame);
  if (code == 200) {
    failStreak = 0;
  } else {
    failStreak++;
    Serial.printf("[ESP32 -> Agent] POST %s | HTTP %d\n", frame.c_str(), code);
  }
  http.end();
}

void syncFromAgentToStm32() {
  if (WiFi.status() != WL_CONNECTED) return;

  bool musicActive = (lastVuRxMs > 0) && ((millis() - lastVuRxMs) < 4000);
  HTTPClient http;
  String url = "http://" + agentHost + ":" + String(agentPort) + "/api/mcu/sync";
  http.begin(url);
  http.setTimeout(musicActive ? 280 : 800);

  int code = http.GET();
  if (code == 200) {
    failStreak = 0;
    String payload = http.getString();
    Serial2.print(payload);
    digitalWrite(LED_BUILTIN_PIN, !digitalRead(LED_BUILTIN_PIN));
  } else {
    failStreak++;
    Serial.printf("[ESP32] Sync loi HTTP %d (%s:%d)\n", code, agentHost.c_str(), agentPort);
    if (!musicActive && failStreak >= 2 && (millis() - lastDiscoverMs > 6000)) {
      lastDiscoverMs = millis();
      discoverAgentOverUdp();
    }
  }
  http.end();
}

void setup() {
  pinMode(LED_BUILTIN_PIN, OUTPUT);
  digitalWrite(LED_BUILTIN_PIN, LOW);

  Serial.begin(115200);
  Serial2.begin(115200, SERIAL_8N1, UART_STM_RX, UART_STM_TX);

  Serial.println("\n=== NexDesk ESP32 Pro Bridge (Wi-Fi Auto + USB Serial) ===");
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASS);

  unsigned long t0 = millis();
  Serial.print("Dang ket noi Wi-Fi");
  while (WiFi.status() != WL_CONNECTED && (millis() - t0 < 12000)) {
    delay(350);
    Serial.print(".");
    digitalWrite(LED_BUILTIN_PIN, !digitalRead(LED_BUILTIN_PIN));
  }

  if (WiFi.status() == WL_CONNECTED) {
    Serial.println("\nDa ket noi Wi-Fi! IP ESP32: " + WiFi.localIP().toString());
    digitalWrite(LED_BUILTIN_PIN, HIGH);
    udpMusic.begin(MUSIC_UDP_PORT);
    Serial.printf("[ESP32] San sang nhan nhac UDP cong %d -> STM32\n", MUSIC_UDP_PORT);
    discoverAgentOverUdp();
  } else {
    Serial.println("\nChua vao duoc Wi-Fi - san sang che do USB Serial Bridge!");
  }
}

void loop() {
  String latestVu = "";
  int sawBeat = 0;
  int vuPkt;
  while ((vuPkt = udpMusic.parsePacket()) > 0) {
    char vuBuf[96];
    int n = udpMusic.read(vuBuf, sizeof(vuBuf) - 1);
    if (n <= 0) continue;
    vuBuf[n] = '\0';
    if (vuBuf[0] != '$') continue;

    if (strncmp(vuBuf, "$VU,", 4) == 0) {
      lastVuRxMs = millis();
      if (strstr(vuBuf, "bt=2") != NULL) sawBeat = 2;
      else if (strstr(vuBuf, "bt=1") != NULL && sawBeat == 0) sawBeat = 1;
      latestVu = String(vuBuf);
      latestVu.trim();
    } else {
      Serial2.print(vuBuf);
      if (vuBuf[n - 1] != '\n') Serial2.print('\n');
    }
  }
  if (latestVu.length() > 0) {
    if (sawBeat > 0 && latestVu.indexOf("bt=0") >= 0) {
      latestVu.replace("bt=0", sawBeat == 2 ? "bt=2" : "bt=1");
    }
    Serial2.println(latestVu);
  }

  while (Serial.available()) {
    char c = (char)Serial.read();
    if (c == '\r') continue;
    if (c == '\n') {
      usbLineBuf.trim();
      if (usbLineBuf.startsWith("$")) {
        Serial2.println(usbLineBuf);
        digitalWrite(LED_BUILTIN_PIN, !digitalRead(LED_BUILTIN_PIN));
      }
      usbLineBuf = "";
    } else if (usbLineBuf.length() < 120) {
      usbLineBuf += c;
    }
  }

  while (Serial2.available()) {
    char c = (char)Serial2.read();
    if (c == '\r') continue;
    if (c == '\n') {
      stmLineBuf.trim();
      if (stmLineBuf.startsWith("$")) {
        sendFrameToAgent(stmLineBuf);
      }
      stmLineBuf = "";
    } else if (stmLineBuf.length() < 120) {
      stmLineBuf += c;
    }
  }

  unsigned long syncEvery = ((lastVuRxMs > 0) && ((millis() - lastVuRxMs) < 4000))
                                ? SYNC_MUSIC_INTERVAL_MS
                                : SYNC_INTERVAL_MS;
  if (millis() - lastSyncMs >= syncEvery) {
    lastSyncMs = millis();
    syncFromAgentToStm32();
  }
}
