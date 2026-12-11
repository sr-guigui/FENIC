// =========================================================================
//  LeiaLab - Robô ESP32 de baixo custo (Dual-Core + Roteador Celular)
//  Núcleo 0 (PRO_CPU): Wi-Fi (STA), HTTP/HTTPS, Telemetria e Busca de JSON
//  Núcleo 1 (APP_CPU): Botões, LED RGB, Motores, Sensores e Interpretador
// =========================================================================
#include <Arduino.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <ArduinoJson.h>
#include <freertos/queue.h>
#include <esp_system.h>

// =========================================================================
//  REDE E SERVIDOR
// =========================================================================
const char* WIFI_SSID    = "NOME_DA_REDE";
const char* WIFI_PASS    = "SENHA_DA_REDE";
const char* SERVIDOR_URL = "http://192.168.0.10:5000";

// =========================================================================
//  PINOS (ligações da PCB)
// =========================================================================
// ---- Ponte H L293D (motores TT amarelos) -------------------------------
const int EN_MOTORES = 23;   // D23 -> EN1 / EN2
const int IN1 = 22;          // D22 -> IN1 (motor ESQUERDO, sentido 1 - trás)
const int IN2 = 21;          // D21 -> IN2 (motor ESQUERDO, sentido 2 - frente)
const int IN3 = 32;          // D32 -> IN3 (motor DIREITO,  sentido 1 - trás)
const int IN4 = 19;          // D19 -> IN4 (motor DIREITO,  sentido 2 - frente)

// ---- Sensor de cor TCS3200 -----------------------------------------------
const int COR_S0  = 33;      // D33 -> S0
const int COR_S1  = 25;      // D25 -> S1
const int COR_S2  = 17;      // TX2 (GPIO17) -> S2
const int COR_S3  = 5;       // D5  -> S3
const int COR_OUT = 16;      // RX2 (GPIO16) -> OUT

// ---- Sensor ultrassônico --------------------------------------------------
const int US_TRIG = 27;      // D27 -> Trig
const int US_ECHO = 26;      // D26 -> Echo

// ---- Botões (INPUT_PULLUP: apertado = LOW) --------------------------------
const int BTN1 = 13;         // D13 -> Botão 1 (equipe seguinte)
const int BTN2 = 12;         // D12 -> Botão 2 (confirma e executa)
const int BTN3 = 14;         // D14 -> Botão 3 (equipe anterior)

// ---- LED RGB ---------------------------------------------------------------
const int LED_R = 15;        // D15 -> canal Vermelho
const int LED_G = 2;         // D2  -> canal Verde
const int LED_B = 4;         // D4  -> canal Azul
const bool ANODO_COMUM = false;

// =========================================================================
//  CALIBRAÇÃO DE MOTORES (FRENTE, TRÁS, ESQUERDA E DIREITA SEPARADOS)
// =========================================================================
// ---- Velocidade de cruzeiro: FRENTE -------------------------------------
int VEL_RETA_ESQ = 190;
int VEL_RETA_DIR = 240;

// ---- Velocidade de cruzeiro: TRÁS ---------------------------------------
int VEL_TRAS_ESQ = 225;
int VEL_TRAS_DIR = 225;

// ---- Velocidade de GIRO: ESQUERDA ---------------------------------------
int GIRO_ESQ_VEL_ESQ = 212;
int GIRO_ESQ_VEL_DIR = 250;

// ---- Velocidade de GIRO: DIREITA ----------------------------------------
int GIRO_DIR_VEL_ESQ = 218;
int GIRO_DIR_VEL_DIR = 220;

// ---- Pulso de arranque (KICK) separado por movimento --------------------
const int KICK_FRENTE_ESQ   = 200;
const int KICK_FRENTE_DIR   = 200;
const int KICK_MS_FRENTE    = 45;

const int KICK_TRAS_ESQ     = 255;
const int KICK_TRAS_DIR     = 235;
const int KICK_MS_TRAS      = 120;

const int KICK_GIRO_ESQ_ESQ = 210;
const int KICK_GIRO_ESQ_DIR = 210;
const int KICK_MS_GIRO_ESQ  = 0;

const int KICK_GIRO_DIR_ESQ = 220;
const int KICK_GIRO_DIR_DIR = 220;
const int KICK_MS_GIRO_DIR  = 0;

// ---- Calibração de distância e ângulos separados ------------------------
float CM_POR_SEGUNDO        = 12.0;
float GRAUS_POR_SEGUNDO_ESQ = 220.0;
float GRAUS_POR_SEGUNDO_DIR = 220.0;

// =========================================================================
//  CALIBRAÇÃO DO SENSOR DE COR (TCS3200)
// =========================================================================
const bool     DEBUG_COR         = true;
const uint32_t COR_LIMITE_ESCURO = 4500;
const float    COR_DOMINANCIA    = 0.86;
const float    FATOR_VERMELHO    = 1.35;
const float    FATOR_VERDE       = 0.985;
const float    FATOR_AZUL        = 1.15;

// =========================================================================
//  TEMPOS E RESPOSTA RÁPIDA
// =========================================================================
const unsigned long PAUSA_ENTRE_MOVIMENTOS_MS = 250;  // Pausa apenas entre movimentos seguidos
const unsigned long INTERVALO_MONITOR_MS      = 12;   // Frequência de checagem durante o movimento
const unsigned long FREIO_DINAMICO_MS         = 130;  // Tempo de travamento das rodas ao parar
const float         MAX_ESPERA_S              = 60.0;
const unsigned long DEBOUNCE_MS               = 220;
const unsigned long TELEMETRIA_MS             = 500;
const uint16_t      HTTP_TIMEOUT_MS           = 2000;
const int           MAX_NIVEL                 = 6;

// =========================================================================
//  PWM compatível com arduino-esp32 2.x e 3.x
// =========================================================================
const int PWM_FREQ_MOTOR = 2000;
const int PWM_FREQ_LED   = 5000;
const int CH_IN1 = 0, CH_IN2 = 1, CH_IN3 = 2, CH_IN4 = 3;
const int CH_R = 4, CH_G = 5, CH_B = 6;

#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 3
  inline void pwmIniciar(int pino, int canal, int freq) { ledcAttach(pino, freq, 8); }
  inline void pwmEscrever(int pino, int canal, int duty) { ledcWrite(pino, duty); }
#else
  inline void pwmIniciar(int pino, int canal, int freq) { ledcSetup(canal, freq, 8); ledcAttachPin(pino, canal); }
  inline void pwmEscrever(int pino, int canal, int duty) { ledcWrite(canal, duty); }
#endif

// =========================================================================
//  EQUIPES (brilho compensado entre R, G e B nos 3,3V)
// =========================================================================
struct Equipe {
  const char* nome;
  uint8_t r, g, b;
};

const Equipe EQUIPES[] = {
  {"vermelho", 95,   0,   0},
  {"verde",     0, 180,   0},
  {"azul",      0,   0, 230}
};
const int TOTAL_EQUIPES = 3;
volatile int equipeAtual = 0;

// =========================================================================
//  ESTADO COMPARTILHADO ENTRE OS DOIS NÚCLEOS (THREAD-SAFE)
// =========================================================================
SemaphoreHandle_t mutexDados;

volatile bool executando = false;
volatile bool abortar = false;
const char* motivoAbort = "";

volatile bool solicitarBuscaPrograma = false;
volatile int  resultadoBuscaPrograma = -2; // -2: aguardando, -1: erro, 0: vazio, 1: ok

// Cache dos sensores (atualizado pelo Núcleo 1, lido pelo Núcleo 0)
float    cacheDist = -1.0f;
String   cacheCor  = "nenhuma";
uint32_t cacheR = 0, cacheG = 0, cacheB = 0;

// Guarda a equipe e a tentativa no momento do evento, antes de trocar de programa.
struct EventoExecucao {
  int equipe;
  char nome[24];
  char detalhe[48];
  char tentativa[33];
  char execucao[33];
};

QueueHandle_t filaEventos = nullptr;
// Usada apenas pelo núcleo que executa o programa.
const char* tentativaEmExecucao = "";
const char* idEmExecucao = "";

// Programa armazenado
JsonDocument programaDoc;
JsonDocument programasSalvos[TOTAL_EQUIPES];  // somente núcleo de rede

// Estado local do Núcleo 1 (execução)
unsigned long ultimoClique = 0;
unsigned long ultimaLeituraIdle = 0;
bool motoresParados = true;
bool paradoPorBloco = false;
bool ultimoBlocoFoiMovimento = false;
bool avisouCorNaoAchada = false;
bool avisouDistNaoVista = false;

// Monitoramento em tempo real das condições "SE" durante movimento
struct CondicaoMonitorada {
  JsonObjectConst bloco;
  bool ultimoEstado;
  bool gatilhoPendente;
  unsigned long instanteGatilhoMs;
};
const int MAX_CONDICOES_MONITORADAS = 8;
CondicaoMonitorada condicoesMonitoradas[MAX_CONDICOES_MONITORADAS];
int totalCondicoesMonitoradas = 0;

// =========================================================================
//  LED (Exclusivo do Núcleo 1)
// =========================================================================
uint8_t ultimoLedR = 0, ultimoLedG = 0, ultimoLedB = 0;

void definirCorRGB(uint8_t r, uint8_t g, uint8_t b) {
  ultimoLedR = r;
  ultimoLedG = g;
  ultimoLedB = b;
  if (ANODO_COMUM) { r = 255 - r; g = 255 - g; b = 255 - b; }
  pwmEscrever(LED_R, CH_R, r);
  pwmEscrever(LED_G, CH_G, g);
  pwmEscrever(LED_B, CH_B, b);
}

void apagarLED() { definirCorRGB(0, 0, 0); }

void mostrarEquipeAtual() {
  int eq = equipeAtual;
  definirCorRGB(EQUIPES[eq].r, EQUIPES[eq].g, EQUIPES[eq].b);
}

void piscarLED(uint8_t r, uint8_t g, uint8_t b, int vezes, int ms) {
  for (int i = 0; i < vezes; i++) {
    definirCorRGB(r, g, b);  delay(ms);
    apagarLED();             delay(ms);
  }
}

// =========================================================================
//  MOTORES (Exclusivo do Núcleo 1)
// =========================================================================
void escreverMotores(int in1, int in2, int in3, int in4) {
  pwmEscrever(IN1, CH_IN1, in1);
  pwmEscrever(IN2, CH_IN2, in2);
  pwmEscrever(IN3, CH_IN3, in3);
  pwmEscrever(IN4, CH_IN4, in4);
}

void parar() {
  // Freio dinâmico do L293D: segura as duas rodas travadas juntas
  escreverMotores(0, 0, 0, 0);
  digitalWrite(EN_MOTORES, HIGH);
  delay(FREIO_DINAMICO_MS);
  digitalWrite(EN_MOTORES, LOW);
  motoresParados = true;
}

void movimentar(int in1, int in2, int in3, int in4, int kickEsq, int kickDir, int kickMs) {
  digitalWrite(EN_MOTORES, HIGH);
  if (motoresParados && kickMs > 0) {
    escreverMotores(in1 ? kickEsq : 0, in2 ? kickEsq : 0,
                    in3 ? kickDir : 0, in4 ? kickDir : 0);
    delay(kickMs);
  }
  escreverMotores(in1, in2, in3, in4);
  motoresParados = false;
}

void frente()   { movimentar(0, VEL_RETA_ESQ, 0, VEL_RETA_DIR, KICK_FRENTE_ESQ,   KICK_FRENTE_DIR,   KICK_MS_FRENTE); }
void tras()     { movimentar(VEL_TRAS_ESQ, 0, VEL_TRAS_DIR, 0, KICK_TRAS_ESQ,     KICK_TRAS_DIR,     KICK_MS_TRAS); }
void esquerda() { movimentar(GIRO_ESQ_VEL_ESQ, 0, 0, GIRO_ESQ_VEL_DIR, KICK_GIRO_ESQ_ESQ, KICK_GIRO_ESQ_DIR, KICK_MS_GIRO_ESQ); }
void direita()  { movimentar(0, GIRO_DIR_VEL_ESQ, GIRO_DIR_VEL_DIR, 0, KICK_GIRO_DIR_ESQ, KICK_GIRO_DIR_DIR, KICK_MS_GIRO_DIR); }

// =========================================================================
//  SENSORES (Exclusivo do Núcleo 1 - atualizam o cache thread-safe)
// =========================================================================
float lerDistanciaCm() {
  digitalWrite(US_TRIG, LOW);
  delayMicroseconds(3);
  digitalWrite(US_TRIG, HIGH);
  delayMicroseconds(10);
  digitalWrite(US_TRIG, LOW);
  // Timeout de 15 ms (~255 cm) garante resposta rápida mesmo sem obstáculo
  unsigned long duracao = pulseIn(US_ECHO, HIGH, 15000);
  if (duracao == 0) return -1;
  return duracao * 0.0343f / 2.0f;
}

float distanciaFiltrada() {
  float v[3];
  for (int i = 0; i < 3; i++) {
    v[i] = lerDistanciaCm();
    if (i < 2) delay(3);
  }
  if (v[0] > v[1]) { float t = v[0]; v[0] = v[1]; v[1] = t; }
  if (v[1] > v[2]) { float t = v[1]; v[1] = v[2]; v[2] = t; }
  if (v[0] > v[1]) { float t = v[0]; v[0] = v[1]; v[1] = t; }

  if (xSemaphoreTake(mutexDados, pdMS_TO_TICKS(10)) == pdTRUE) {
    cacheDist = v[1];
    xSemaphoreGive(mutexDados);
  }
  return v[1];
}

float distanciaParaComparar() {
  float d = distanciaFiltrada();
  return (d < 0) ? 999.0f : d;
}

uint32_t lerFiltroCor(bool s2, bool s3) {
  digitalWrite(COR_S2, s2);
  digitalWrite(COR_S3, s3);
  // 1,5 ms estabiliza os fotodiodos sem atrasar o movimento;
  // timeout de 9 ms já garante valor > COR_LIMITE_ESCURO (4500)
  delayMicroseconds(1500);
  uint32_t p = pulseIn(COR_OUT, LOW, 9000);
  return (p == 0) ? 9000 : p;
}

const char* lerCor(uint32_t &r, uint32_t &g, uint32_t &b) {
  uint8_t prevR = ultimoLedR, prevG = ultimoLedG, prevB = ultimoLedB;
  bool ledEstavaAceso = (prevR != 0 || prevG != 0 || prevB != 0);
  if (ledEstavaAceso) {
    apagarLED();
    delayMicroseconds(500);
  }

  digitalWrite(COR_S0, HIGH);
  digitalWrite(COR_S1, LOW);

  r = lerFiltroCor(LOW,  LOW);
  g = lerFiltroCor(HIGH, HIGH);
  b = lerFiltroCor(LOW,  HIGH);

  if (ledEstavaAceso) {
    definirCorRGB(prevR, prevG, prevB);
  }

  uint32_t rCal = (uint32_t)(r * FATOR_VERMELHO);
  uint32_t gCal = (uint32_t)(g * FATOR_VERDE);
  uint32_t bCal = (uint32_t)(b * FATOR_AZUL);

  const char* resultado = "nenhuma";
  uint32_t menor = min(rCal, min(gCal, bCal));
  uint32_t maior = max(rCal, max(gCal, bCal));

  if (menor <= COR_LIMITE_ESCURO && menor < maior * COR_DOMINANCIA) {
    if      (rCal < gCal * COR_DOMINANCIA && rCal < bCal * COR_DOMINANCIA) resultado = "vermelho";
    else if (gCal < rCal * COR_DOMINANCIA && gCal < bCal * COR_DOMINANCIA) resultado = "verde";
    else if (bCal < rCal * COR_DOMINANCIA && bCal < gCal * COR_DOMINANCIA) resultado = "azul";
  }

  if (xSemaphoreTake(mutexDados, pdMS_TO_TICKS(10)) == pdTRUE) {
    cacheCor = resultado;
    cacheR = r; cacheG = g; cacheB = b;
    xSemaphoreGive(mutexDados);
  }

  if (DEBUG_COR) {
    static const char* ultimaCorLogada = "";
    static unsigned long ultimoLogCorMs = 0;
    unsigned long agora = millis();
    if (strcmp(resultado, ultimaCorLogada) != 0 || (agora - ultimoLogCorMs >= 250)) {
      ultimaCorLogada = resultado;
      ultimoLogCorMs = agora;
      Serial.printf("[COR] bruto=(%lu, %lu, %lu) | cal=(R:%lu G:%lu B:%lu) -> %s\n",
                    (unsigned long)r, (unsigned long)g, (unsigned long)b,
                    (unsigned long)rCal, (unsigned long)gCal, (unsigned long)bCal,
                    resultado);
    }
  }

  return resultado;
}

const char* lerCor() {
  uint32_t r, g, b;
  return lerCor(r, g, b);
}

// =========================================================================
//  ENFILEIRAR EVENTO (Chamado pelo Núcleo 1, enviado pelo Núcleo 0)
// =========================================================================
void enfileirarEvento(const char* evento, const char* detalhe = "") {
  EventoExecucao item{};
  item.equipe = equipeAtual;
  snprintf(item.nome, sizeof(item.nome), "%s", evento);
  snprintf(item.detalhe, sizeof(item.detalhe), "%s", detalhe);
  snprintf(item.tentativa, sizeof(item.tentativa), "%s", tentativaEmExecucao);
  snprintf(item.execucao, sizeof(item.execucao), "%s", idEmExecucao);
  if (!filaEventos || xQueueSend(filaEventos, &item, 0) != pdTRUE) {
    Serial.println("[Eventos] Fila cheia ou indisponível.");
  }
}

// =========================================================================
//  FUNÇÕES DE REDE (Executadas exclusivamente no Núcleo 0)
// =========================================================================
bool iniciarHttp(HTTPClient& http, WiFiClientSecure& secureClient, const String& url) {
  http.setConnectTimeout(HTTP_TIMEOUT_MS);
  http.setTimeout(HTTP_TIMEOUT_MS);
  if (url.startsWith("https://")) {
    secureClient.setInsecure();
    return http.begin(secureClient, url);
  }
  return http.begin(url);
}

bool postJson(const char* caminho, const String& corpo, JsonDocument* resposta) {
  if (WiFi.status() != WL_CONNECTED) return false;
  HTTPClient http;
  WiFiClientSecure secureClient;
  String url = String(SERVIDOR_URL) + caminho;
  if (!iniciarHttp(http, secureClient, url)) return false;

  http.addHeader("Content-Type", "application/json");
  int codigo = http.POST(corpo);
  bool ok = (codigo == 200);
  if (resposta && codigo > 0) {
    DeserializationError erro = deserializeJson(*resposta, http.getString());
    if (erro) {
      Serial.printf("[Rede] Resposta inválida em %s: %s\n", caminho, erro.c_str());
      ok = false;
    }
  }
  if (codigo != 200) Serial.printf("[Rede] POST %s: HTTP %d\n", caminho, codigo);
  http.end();
  return ok;
}

void processarEventoPendente() {
  static unsigned long ultimaFalha = 0;
  static bool aguardaNovaTentativa = false;
  if (aguardaNovaTentativa && millis() - ultimaFalha < 1000) return;

  EventoExecucao item{};
  if (!filaEventos || xQueuePeek(filaEventos, &item, 0) != pdTRUE) return;
  JsonDocument doc;
  doc["equipe"] = EQUIPES[item.equipe].nome;
  doc["evento"] = item.nome;
  doc["detalhe"] = item.detalhe;
  doc["tentativa"] = item.tentativa;
  doc["execucao"] = item.execucao;
  String corpo;
  serializeJson(doc, corpo);
  if (postJson("/api/esp/evento", corpo, nullptr)) {
    xQueueReceive(filaEventos, &item, 0);
    Serial.printf("[ESP32] Evento confirmado: %s (%s)\n", item.nome, EQUIPES[item.equipe].nome);
    aguardaNovaTentativa = false;
  } else {
    ultimaFalha = millis();
    aguardaNovaTentativa = true;
  }
}

bool baixarPrograma(int equipe, JsonDocument& destino) {
  HTTPClient http;
  WiFiClientSecure secureClient;
  String url = String(SERVIDOR_URL) + "/pegar/" + EQUIPES[equipe].nome;
  if (!iniciarHttp(http, secureClient, url)) return false;
  int codigo = http.GET();
  bool ok = false;
  if (codigo == 200) {
    DeserializationError erro = deserializeJson(destino, http.getString());
    ok = !erro;
    if (erro) Serial.printf("[Rede] Programa inválido: %s\n", erro.c_str());
  } else {
    Serial.printf("[Rede] GET %s: HTTP %d\n", url.c_str(), codigo);
  }
  http.end();
  return ok;
}

bool confirmarInicio(int equipe, const JsonDocument& programa, const char* id) {
  JsonDocument doc;
  doc["equipe"] = EQUIPES[equipe].nome;
  doc["evento"] = "inicio";
  doc["tentativa"] = programa["tentativa"];
  doc["execucao"] = id;
  String corpo;
  serializeJson(doc, corpo);
  JsonDocument resposta;
  bool ok = postJson("/api/esp/evento", corpo, &resposta) && (resposta["ok"] | false);
  if (ok) {
    Serial.printf("[ESP32] %s\n", resposta["mensagem"] | "Execução confirmada.");
  } else {
    Serial.printf("[ESP32] Início sem confirmação: %s\n", resposta["erro"] | "Sem resposta válida do servidor.");
  }
  return ok;
}

int prepararExecucao(int equipe) {
  if (WiFi.status() != WL_CONNECTED) return -1;
  JsonDocument& salvo = programasSalvos[equipe];
  char id[33];
  snprintf(id, sizeof(id), "%08lx%08lx%08lx%08lx",
           (unsigned long)esp_random(), (unsigned long)esp_random(),
           (unsigned long)esp_random(), (unsigned long)esp_random());

  if (salvo["tentativa"].isNull() || !confirmarInicio(equipe, salvo, id)) {
    JsonDocument atualizado;
    if (!baixarPrograma(equipe, atualizado)) return -1;
    salvo = atualizado;
    if (salvo["programa"].as<JsonArrayConst>().size() == 0) return 0;
    if (!confirmarInicio(equipe, salvo, id)) return -1;
  }

  if (xSemaphoreTake(mutexDados, pdMS_TO_TICKS(100)) != pdTRUE) return -1;
  programaDoc = salvo;
  programaDoc["execucao"] = String(id);
  xSemaphoreGive(mutexDados);
  return 1;
}

void processarBuscaPrograma() {
  if (!solicitarBuscaPrograma) return;
  resultadoBuscaPrograma = prepararExecucao(equipeAtual);
  solicitarBuscaPrograma = false;
}

void enviarTelemetria() {
  float dist = -1.0f;
  String cor = "nenhuma";
  uint32_t r = 0, g = 0, b = 0;

  if (xSemaphoreTake(mutexDados, pdMS_TO_TICKS(20)) == pdTRUE) {
    dist = cacheDist;
    cor  = cacheCor;
    r = cacheR; g = cacheG; b = cacheB;
    xSemaphoreGive(mutexDados);
  }

  JsonDocument doc;
  doc["equipe"] = EQUIPES[equipeAtual].nome;
  doc["estado"] = executando ? "executando" : "ocioso";
  if (dist < 0) doc["dist"] = nullptr; else doc["dist"] = ((int)(dist * 10)) / 10.0;
  doc["cor"] = cor;
  doc["r"] = r; doc["g"] = g; doc["b"] = b;
  if (!executando) {
    JsonObject salvos = doc["programas_salvos"].to<JsonObject>();
    for (int i = 0; i < TOTAL_EQUIPES; ++i) {
      salvos[EQUIPES[i].nome] = programasSalvos[i]["tentativa"] | "";
    }
  }
  String corpo;
  serializeJson(doc, corpo);

  JsonDocument resp;
  if (postJson("/api/esp/telemetria", corpo, &resp)) {
    bool pedirParar = resp["parar"] | false;
    if (pedirParar && executando) {
      motivoAbort = "botao parar na tela";
      abortar = true;
    }
    JsonObjectConst atualizar = resp["atualizar"].as<JsonObjectConst>();
    for (int i = 0; i < TOTAL_EQUIPES; ++i) {
      JsonObjectConst programa = atualizar[EQUIPES[i].nome].as<JsonObjectConst>();
      if (!programa.isNull()) programasSalvos[i].set(programa);
    }
  }
}

// ---- Tarefa dedicada ao Núcleo 0 -----------------------------------------
void tarefaRede(void* parametro) {
  unsigned long ultimaTelemetria = 0;
  unsigned long ultimaReconexao = 0;

  for (;;) {
    if (WiFi.status() != WL_CONNECTED) {
      if (solicitarBuscaPrograma) {
        processarBuscaPrograma();
      }
      unsigned long agora = millis();
      if (agora - ultimaReconexao > 5000) {
        ultimaReconexao = agora;
        Serial.println("[Rede] Wi-Fi caiu, reconectando...");
        WiFi.reconnect();
      }
      vTaskDelay(pdMS_TO_TICKS(20));
      continue;
    }

    processarBuscaPrograma();

    unsigned long agora = millis();
    if (agora - ultimaTelemetria >= TELEMETRIA_MS) {
      ultimaTelemetria = agora;
      enviarTelemetria();
    }

    processarEventoPendente();
    vTaskDelay(pdMS_TO_TICKS(5)); // libera o watchdog do Núcleo 0
  }
}

// =========================================================================
//  BOTÕES E PARADA DE SEGURANÇA (Núcleo 1 - sem bloqueio de rede)
// =========================================================================
bool algumBotaoApertado() {
  return digitalRead(BTN1) == LOW || digitalRead(BTN2) == LOW || digitalRead(BTN3) == LOW;
}

void aguardarSoltarBotoes() {
  while (algumBotaoApertado()) delay(10);
  delay(80);
}

bool deveAbortar() {
  if (abortar) return true;
  if (algumBotaoApertado()) {
    motivoAbort = "botao do robo";
    abortar = true;
    return true;
  }
  return false;
}

bool esperarMs(unsigned long ms) {
  unsigned long ini = millis();
  while (millis() - ini < ms) {
    if (deveAbortar()) return false;
    delay(5);
  }
  return !abortar;
}

// =========================================================================
//  MONITORAMENTO RÁPIDO DE CONDIÇÕES DURANTE MOVIMENTO (Núcleo 1)
// =========================================================================
bool compararDistancia(const char* op, float v) {
  float d = distanciaParaComparar();
  return (op[0] == '<') ? (d < v) : (d > v);
}

bool avaliarCondicaoSe(JsonObjectConst b) {
  const char* sensor = b["s"] | "dist";
  if (strcmp(sensor, "cor") == 0) {
    const char* esperada = b["v"] | "nenhuma";
    return strcmp(lerCor(), esperada) == 0;
  } else {
    const char* op = b["op"] | "<";
    float v = b["v"] | 20.0f;
    return compararDistancia(op, v);
  }
}

bool mesmoBlocoSe(JsonObjectConst a, JsonObjectConst b) {
  const char* sA = a["s"] | "dist";
  const char* sB = b["s"] | "dist";
  if (strcmp(sA, sB) != 0) return false;
  if (strcmp(sA, "cor") == 0) {
    return strcmp(a["v"] | "", b["v"] | "") == 0;
  }
  return strcmp(a["op"] | "<", b["op"] | "<") == 0 &&
         fabsf((a["v"] | 20.0f) - (b["v"] | 20.0f)) < 0.01f;
}

void atualizarRegistroCondicao(JsonObjectConst b, bool estado) {
  for (int i = 0; i < totalCondicoesMonitoradas; i++) {
    if (mesmoBlocoSe(condicoesMonitoradas[i].bloco, b)) {
      condicoesMonitoradas[i].ultimoEstado = estado;
      return;
    }
  }
  if (totalCondicoesMonitoradas < MAX_CONDICOES_MONITORADAS) {
    condicoesMonitoradas[totalCondicoesMonitoradas].bloco = b;
    condicoesMonitoradas[totalCondicoesMonitoradas].ultimoEstado = estado;
    condicoesMonitoradas[totalCondicoesMonitoradas].gatilhoPendente = false;
    condicoesMonitoradas[totalCondicoesMonitoradas].instanteGatilhoMs = 0;
    totalCondicoesMonitoradas++;
  }
}

bool consumirGatilhoPendente(JsonObjectConst b) {
  for (int i = 0; i < totalCondicoesMonitoradas; i++) {
    if (mesmoBlocoSe(condicoesMonitoradas[i].bloco, b)) {
      if (condicoesMonitoradas[i].gatilhoPendente) {
        condicoesMonitoradas[i].gatilhoPendente = false;
        if (millis() - condicoesMonitoradas[i].instanteGatilhoMs <= 250) {
          return true;
        }
      }
      return false;
    }
  }
  return false;
}

void registrarCondicoesIniciais(JsonArrayConst blocos, int nivel) {
  if (nivel > MAX_NIVEL) return;
  for (JsonObjectConst b : blocos) {
    const char* tipo = b["t"] | "";
    if (strcmp(tipo, "se") == 0) {
      atualizarRegistroCondicao(b, avaliarCondicaoSe(b));
      registrarCondicoesIniciais(b["c"].as<JsonArrayConst>(), nivel + 1);
      registrarCondicoesIniciais(b["e"].as<JsonArrayConst>(), nivel + 1);
    } else if (strcmp(tipo, "repetir") == 0) {
      registrarCondicoesIniciais(b["c"].as<JsonArrayConst>(), nivel + 1);
    }
  }
}

bool algumaCondicaoMudou() {
  for (int i = 0; i < totalCondicoesMonitoradas; i++) {
    bool atual = avaliarCondicaoSe(condicoesMonitoradas[i].bloco);
    if (atual != condicoesMonitoradas[i].ultimoEstado) {
      if (atual) {
        condicoesMonitoradas[i].gatilhoPendente = true;
        condicoesMonitoradas[i].instanteGatilhoMs = millis();
      }
      return true;
    }
  }
  return false;
}

bool esperarMovimentoMs(unsigned long ms) {
  unsigned long ini = millis();
  unsigned long ultimaChecagem = 0;

  while (millis() - ini < ms) {
    if (deveAbortar()) return false;

    unsigned long agora = millis();
    if (totalCondicoesMonitoradas > 0 && (agora - ultimaChecagem >= INTERVALO_MONITOR_MS)) {
      ultimaChecagem = agora;
      if (algumaCondicaoMudou()) {
        Serial.println("  [REACAO RAPIDA] Condicao alterada durante movimento!");
        return true; // Sai imediatamente para frear e executar a nova decisão
      }
    }
    delay(2);
  }
  return !abortar;
}

// =========================================================================
//  INTERPRETADOR DOS BLOCOS (Núcleo 1)
// =========================================================================
bool executarBlocos(JsonArrayConst blocos, int nivel);

bool blocoAndar(JsonObjectConst b) {
  const char* dir = b["d"] | "frente";
  float cm = b["cm"] | 0.0f;
  unsigned long ms = (unsigned long)(cm / CM_POR_SEGUNDO * 1000.0f);
  ms = constrain(ms, 100UL, 20000UL);
  Serial.printf("ANDAR %s %.0f cm (%lu ms)\n", dir, cm, ms);

  if (strcmp(dir, "tras") == 0) tras(); else frente();
  bool ok = esperarMovimentoMs(ms);
  parar();
  ultimoBlocoFoiMovimento = true;
  return ok;
}

bool blocoGirar(JsonObjectConst b) {
  const char* dir = b["d"] | "direita";
  float graus = b["g"] | 0.0f;
  bool ehEsquerda = (strcmp(dir, "esquerda") == 0);
  float grausPorSeg = ehEsquerda ? GRAUS_POR_SEGUNDO_ESQ : GRAUS_POR_SEGUNDO_DIR;
  unsigned long ms = (unsigned long)(graus / grausPorSeg * 1000.0f);
  ms = constrain(ms, 80UL, 6000UL);
  Serial.printf("GIRAR %s %.0f graus (%lu ms)\n", dir, graus, ms);

  if (ehEsquerda) esquerda(); else direita();
  bool ok = esperarMovimentoMs(ms);
  parar();
  ultimoBlocoFoiMovimento = true;
  return ok;
}

bool blocoRepetir(JsonObjectConst b, int nivel) {
  int vezes = constrain((int)(b["n"] | 1), 1, 50);
  Serial.printf("REPETIR %d vezes\n", vezes);
  for (int i = 0; i < vezes; i++) {
    if (!executarBlocos(b["c"].as<JsonArrayConst>(), nivel + 1)) return false;
  }
  return true;
}

bool blocoSe(JsonObjectConst b, int nivel) {
  const char* sensor = b["s"] | "dist";
  bool condicao = false;
  bool gatilho = consumirGatilhoPendente(b);

  if (strcmp(sensor, "cor") == 0) {
    const char* esperada = b["v"] | "nenhuma";
    const char* lida = lerCor();
    condicao = gatilho || (strcmp(lida, esperada) == 0);
    Serial.printf("SE cor == %s ? lida=%s -> %s\n", esperada, lida, condicao ? "SIM" : "NAO");
  } else {
    const char* op = b["op"] | "<";
    float v = b["v"] | 20.0f;
    condicao = gatilho || compararDistancia(op, v);
    Serial.printf("SE distancia %s %.0f ? -> %s\n", op, v, condicao ? "SIM" : "NAO");
  }
  atualizarRegistroCondicao(b, condicao);
  JsonArrayConst caminho = condicao ? b["c"].as<JsonArrayConst>() : b["e"].as<JsonArrayConst>();
  return executarBlocos(caminho, nivel + 1);
}

bool blocoEsperarDistancia(JsonObjectConst b) {
  const char* op = b["op"] | "<";
  float v = b["v"] | 20.0f;
  float seg = b["seg"] | 5.0f;
  Serial.printf("ULTRASSONICO esperar distancia %s %.0f por ate %.0f s\n", op, v, seg);
  unsigned long limite = millis() + (unsigned long)(seg * 1000);
  while (millis() < limite) {
    if (deveAbortar()) return false;
    if (compararDistancia(op, v)) { Serial.println("  condicao atingida"); return true; }
    if (!esperarMs(10)) return false;
  }
  Serial.println("  tempo esgotado");
  if (!avisouDistNaoVista) {
    avisouDistNaoVista = true;
    char det[16];
    snprintf(det, sizeof(det), "%s%d", op, (int)v);
    enfileirarEvento("obstaculo_nao_visto", det);
  }
  return true;
}

bool blocoEsperarCor(JsonObjectConst b) {
  const char* esperada = b["v"] | "nenhuma";
  float seg = b["seg"] | 5.0f;
  Serial.printf("COR esperar %s por ate %.0f s\n", esperada, seg);
  unsigned long limite = millis() + (unsigned long)(seg * 1000);
  while (millis() < limite) {
    if (deveAbortar()) return false;
    if (strcmp(lerCor(), esperada) == 0) { Serial.println("  cor lida"); return true; }
    if (!esperarMs(10)) return false;
  }
  Serial.println("  tempo esgotado");
  if (!avisouCorNaoAchada) {
    avisouCorNaoAchada = true;
    enfileirarEvento("cor_nao_achada", esperada);
  }
  return true;
}

bool blocoIntervalo(JsonObjectConst b) {
  float seg = b["seg"] | 1.0f;
  seg = constrain(seg, 0.1f, MAX_ESPERA_S);
  Serial.printf("INTERVALO %.1f s\n", seg);
  parar();
  ultimoBlocoFoiMovimento = false;
  return esperarMs((unsigned long)(seg * 1000.0f));
}

bool blocoParar() {
  Serial.println("PARAR (bloco): encerrando o programa");
  parar();
  ultimoBlocoFoiMovimento = false;
  paradoPorBloco = true;
  motivoAbort = "bloco parar";
  abortar = true;
  return false;
}

bool executarBlocos(JsonArrayConst blocos, int nivel) {
  if (nivel > MAX_NIVEL) return true;
  for (JsonObjectConst b : blocos) {
    if (deveAbortar()) return false;
    const char* tipo = b["t"] | "";
    bool ok = true;

    bool ehMovimento = strcmp(tipo, "andar") == 0 || strcmp(tipo, "girar") == 0;
    if (ehMovimento && ultimoBlocoFoiMovimento && PAUSA_ENTRE_MOVIMENTOS_MS > 0) {
      if (!esperarMs(PAUSA_ENTRE_MOVIMENTOS_MS)) return false;
    }

    if      (strcmp(tipo, "andar")   == 0) ok = blocoAndar(b);
    else if (strcmp(tipo, "girar")   == 0) ok = blocoGirar(b);
    else if (strcmp(tipo, "repetir") == 0) ok = blocoRepetir(b, nivel);
    else if (strcmp(tipo, "se")      == 0) ok = blocoSe(b, nivel);
    else if (strcmp(tipo, "dist")    == 0) ok = blocoEsperarDistancia(b);
    else if (strcmp(tipo, "cor")     == 0) ok = blocoEsperarCor(b);
    else if (strcmp(tipo, "espera")  == 0) ok = blocoIntervalo(b);
    else if (strcmp(tipo, "parar")   == 0) ok = blocoParar();
    else { Serial.print("Bloco desconhecido ignorado: "); Serial.println(tipo); }

    if (!ok) return false;
  }
  return true;
}

// =========================================================================
//  FLUXO DO BOTÃO 2 (Núcleo 1 pede o programa ao Núcleo 0 e executa)
// =========================================================================
bool temBlocoCondicao(JsonArrayConst blocos) {
  for (JsonObjectConst b : blocos) {
    const char* tipo = b["t"] | "";
    if (strcmp(tipo, "se") == 0) return true;
    if (strcmp(tipo, "repetir") == 0) {
      if (temBlocoCondicao(b["c"].as<JsonArrayConst>())) return true;
    }
  }
  return false;
}

int aguardarProgramaDoNucleo0() {
  resultadoBuscaPrograma = -2;
  solicitarBuscaPrograma = true;
  while (solicitarBuscaPrograma) {
    delay(10);
  }
  return resultadoBuscaPrograma;
}

void confirmarEExecutar() {
  Serial.printf("\n=== Equipe %s confirmada ===\n", EQUIPES[equipeAtual].nome);

  piscarLED(0, 180, 0, 2, 150);
  aguardarSoltarBotoes();

  while (true) {
    int resultado = aguardarProgramaDoNucleo0();
    if (resultado < 0) {
      Serial.println("Nao consegui falar com o servidor.");
      piscarLED(95, 180, 230, 4, 120);
      break;
    } else if (resultado == 0) {
      Serial.println("Nenhum programa enviado ainda por esta equipe.");
      enfileirarEvento("vazio");
      piscarLED(95, 180, 230, 2, 300);
      break;
    }

    JsonDocument copiaPrograma;
    if (xSemaphoreTake(mutexDados, pdMS_TO_TICKS(100)) == pdTRUE) {
      copiaPrograma = programaDoc;
      xSemaphoreGive(mutexDados);
    }

    if (copiaPrograma["execucao"].isNull()) break;
    tentativaEmExecucao = copiaPrograma["tentativa"] | "";
    idEmExecucao = copiaPrograma["execucao"] | "";
    mostrarEquipeAtual();
    executando = true;
    abortar = false;
    paradoPorBloco = false;
    ultimoBlocoFoiMovimento = false;
    totalCondicoesMonitoradas = 0;
    motivoAbort = "";
    avisouCorNaoAchada = false;
    avisouDistNaoVista = false;

    JsonArrayConst prog = copiaPrograma["programa"].as<JsonArrayConst>();
    registrarCondicoesIniciais(prog, 0);

    bool modoContinuo = temBlocoCondicao(prog);
    bool concluiu = true;
    bool observouCicloCompleto = false;

    if (!esperarMs(600)) {
      concluiu = false;
    } else if (modoContinuo) {
      Serial.println("Modo continuo ativo: monitorando condicoes em tempo real...");
      while (!deveAbortar()) {
        if (!executarBlocos(prog, 0)) {
          concluiu = false;
          break;
        }
        observouCicloCompleto = true;
        if (!esperarMs(5)) {
          concluiu = false;
          break;
        }
      }
      if (abortar) concluiu = false;
    } else {
      concluiu = executarBlocos(prog, 0);
    }

    parar();
    executando = false;

    if (paradoPorBloco) {
      Serial.println("=== Parado pelo bloco PARAR ===");
      enfileirarEvento("parou_bloco");
      piscarLED(0, 180, 0, 2, 150);
    } else if (!concluiu && observouCicloCompleto && strcmp(motivoAbort, "botao do robo") == 0) {
      Serial.println("=== Observacao do modo continuo concluida ===");
      enfileirarEvento("fim");
    } else if (!concluiu) {
      Serial.print("=== Execucao abortada: ");
      Serial.print(motivoAbort);
      Serial.println(" ===");
      enfileirarEvento("abortado", motivoAbort);
      piscarLED(95, 0, 0, 2, 150);
    } else {
      Serial.println("=== Programa concluido ===");
      enfileirarEvento("fim");
      piscarLED(0, 180, 0, 2, 150);
    }

    tentativaEmExecucao = "";
    idEmExecucao = "";
    aguardarSoltarBotoes();
    mostrarEquipeAtual();
    break;
  }
}

// =========================================================================
//  SETUP E LOOP PRINCIPAL (Núcleo 1 - APP_CPU)
// =========================================================================
void setup() {
  Serial.begin(115200);
  delay(200);
  Serial.println("\n=== Iniciando LeiaLab ESP32 (Dual-Core) ===");

  pinMode(EN_MOTORES, OUTPUT);
  digitalWrite(EN_MOTORES, LOW);

  pwmIniciar(IN1, CH_IN1, PWM_FREQ_MOTOR);
  pwmIniciar(IN2, CH_IN2, PWM_FREQ_MOTOR);
  pwmIniciar(IN3, CH_IN3, PWM_FREQ_MOTOR);
  pwmIniciar(IN4, CH_IN4, PWM_FREQ_MOTOR);
  escreverMotores(0, 0, 0, 0);

  pinMode(COR_S0, OUTPUT);
  pinMode(COR_S1, OUTPUT);
  pinMode(COR_S2, OUTPUT);
  pinMode(COR_S3, OUTPUT);
  pinMode(COR_OUT, INPUT);
  digitalWrite(COR_S0, HIGH);
  digitalWrite(COR_S1, LOW);

  pinMode(US_TRIG, OUTPUT);
  digitalWrite(US_TRIG, LOW);
  pinMode(US_ECHO, INPUT);

  pinMode(BTN1, INPUT_PULLUP);
  pinMode(BTN2, INPUT_PULLUP);
  pinMode(BTN3, INPUT_PULLUP);

  pwmIniciar(LED_R, CH_R, PWM_FREQ_LED);
  pwmIniciar(LED_G, CH_G, PWM_FREQ_LED);
  pwmIniciar(LED_B, CH_B, PWM_FREQ_LED);
  apagarLED();

  mutexDados = xSemaphoreCreateMutex();
  filaEventos = xQueueCreate(16, sizeof(EventoExecucao));

  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  Serial.printf("Conectando ao Wi-Fi '%s'", WIFI_SSID);

  unsigned long iniWifi = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - iniWifi < 8000) {
    definirCorRGB(0, 0, 230);
    delay(150);
    apagarLED();
    delay(150);
    Serial.print(".");
  }
  Serial.println();

  if (WiFi.status() == WL_CONNECTED) {
    Serial.print("Wi-Fi conectado! IP: ");
    Serial.println(WiFi.localIP());
    piscarLED(0, 180, 0, 2, 120);
  } else {
    Serial.println("Wi-Fi ainda nao conectou; tentando em segundo plano...");
    piscarLED(95, 180, 230, 2, 120);
  }

  xTaskCreatePinnedToCore(
    tarefaRede,
    "TarefaRede",
    8192,
    NULL,
    1,
    NULL,
    0   // Núcleo 0 (PRO_CPU)
  );

  mostrarEquipeAtual();
  Serial.printf("Pronto! Equipe inicial: %s\n", EQUIPES[equipeAtual].nome);
}

void loop() {
  unsigned long agora = millis();

  if (agora - ultimaLeituraIdle >= 250) {
    ultimaLeituraIdle = agora;
    distanciaFiltrada();
    lerCor();
  }

  if (agora - ultimoClique >= DEBOUNCE_MS) {
    if (digitalRead(BTN1) == LOW) {
      ultimoClique = agora;
      equipeAtual = (equipeAtual + 1) % TOTAL_EQUIPES;
      mostrarEquipeAtual();
      Serial.printf("Equipe selecionada: %s\n", EQUIPES[equipeAtual].nome);
      aguardarSoltarBotoes();
    } else if (digitalRead(BTN3) == LOW) {
      ultimoClique = agora;
      equipeAtual = (equipeAtual - 1 + TOTAL_EQUIPES) % TOTAL_EQUIPES;
      mostrarEquipeAtual();
      Serial.printf("Equipe selecionada: %s\n", EQUIPES[equipeAtual].nome);
      aguardarSoltarBotoes();
    } else if (digitalRead(BTN2) == LOW) {
      ultimoClique = agora;
      confirmarEExecutar();
      ultimoClique = millis();
    }
  }

  delay(10);
}
