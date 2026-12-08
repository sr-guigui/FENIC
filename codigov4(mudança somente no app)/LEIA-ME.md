# LeiaLab com leitura offline

A leitura automática dos feedbacks do aluno funciona pela rede local. Prepare o
computador que roda o servidor antes de desligar a internet.

## Preparação no Windows

1. Extraia o ZIP e abra o terminal na pasta `interface(aluno&professor)`.
   Use Python 3.11 ou 3.12 de 64 bits.
2. Com internet, execute `python preparar_offline.py`. O comando instala o Piper
   e a biblioteca de certificados e baixa o modelo Dii (cerca de 64 MB), o leitor
   de QR e o Sortable. A preparação gera `teste_voz_dii.wav` nessa mesma pasta.
3. Rode `python app_esp32.py`. No PC do servidor, abra
   `http://localhost:5000/aluno`. Nos outros aparelhos, abra o endereço HTTPS
   para alunos que o servidor imprime e use um certificado aceito pelo
   navegador para câmera e microfone. O ESP32 continua apontando para a porta
   5000 do servidor.
4. Abra a página do aluno, escolha a equipe e envie um programa para receber um
   feedback e testar a leitura. O título do botão de som mostra a voz usada.
   Para testar sem internet, desligue a conexão WAN e mantenha o PC, os
   aparelhos e o ESP32 ligados à mesma rede.

## Seleção de voz

- **Edge** tenta a Francisca em português do Brasil quando o navegador a expõe
  como voz local. Se estiver indisponível ou falhar, o servidor gera o áudio com
  a voz Dii.
- **Chrome e outros navegadores** recebem o áudio com a voz neural feminina Dii
  em português brasileiro. O Piper roda no próprio computador do servidor.
  Chrome e os aparelhos dos alunos precisam apenas acessar o LeiaLab.
- **Windows 11** oferece uma Francisca baixável para o Narrador. Em
  `Win + Ctrl + N`, use **Narrator’s voice → Add natural voices → Francisca**.
  Para conferir se o Edge também a disponibiliza à página, abra o Console
  (F12) e execute:

  ```js
  speechSynthesis.getVoices().filter(voz => /Francisca/i.test(voz.name))
  ```

  A voz precisa ter `localService: true`. A Francisca marcada como online no
  menu Ler em voz alta depende da internet. O LeiaLab usa a Dii offline nesses
  aparelhos. A instalação no Narrador, sozinha, pode não expor a voz ao Edge.

A Dii tem sotaque brasileiro e timbre feminino próprio. Ouça o WAV de teste
antes da apresentação. Os comandos falados ao microfone continuam usando o
reconhecimento do navegador e o respectivo pacote de voz, quando disponível.

- Modelo [Dii, de Phoonnx / OpenVoiceOS](https://huggingface.co/Phoonnx/pipertts_pt-BR_dii) · CC BY-NC-ND 4.0.
- Motor de síntese [Piper](https://github.com/OHF-Voice/piper1-gpl) · GPL-3.0-or-later.
