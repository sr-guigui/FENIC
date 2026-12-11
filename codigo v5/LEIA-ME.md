# LeiaLab V5

## Servidor e páginas

Use Python 3.10 ou superior. As páginas, o leitor de QR e o Sortable já estão na pasta da interface. Em um terminal na pasta `interface(aluno&professor)`, disponibilize `GROQ_API_KEY` nas variáveis do processo por meio das configurações de segredos do seu ambiente. Use `GROQ_MODEL` para selecionar outro modelo disponível na Groq com suporte a respostas JSON. O padrão é `llama-3.3-70b-versatile`.

```sh
python app_esp32.py
```

No computador do servidor, abra `http://localhost:5000/professor` para escolher um desafio e `http://localhost:5000/aluno` para montar o programa. Para usar câmera e microfone em outros aparelhos, use a porta HTTPS 5443 com um certificado aceito pelo navegador do aparelho. Em uma rede com saída restrita, conceda acesso a `api.groq.com` para o servidor. Use o servidor em uma rede local de confiança.

## Aula e feedback

1. O professor escolhe o desafio. A equipe monta e envia o programa. O ESP32 sincroniza em segundo plano os programas das equipes e guarda as cópias na memória enquanto está ligado.
2. Selecione a cor da equipe no robô e aperte o botão 2. O ESP32 confirma o início com o servidor antes de mover os motores. O servidor publica “Parabéns” ou “Quase lá” nas páginas que estiverem abertas na cor selecionada. O resultado compara o JSON com os critérios do desafio.
3. Ao terminar, a equipe que acertou recebe um incentivo para seguir ao próximo exercício quando o professor liberar. Se errou, a Groq compara o programa executado com o desafio para escolher uma dica sem revelar a resposta. Se a Groq estiver indisponível, o servidor usa uma dica local. Nos programas contínuos, o botão físico encerra a observação após pelo menos um ciclo completo. Uma parada de emergência registra a interrupção e permite tentar novamente.

O robô precisa conseguir falar com o servidor para confirmar cada início. Gravar um programa novo enquanto o robô está andando prepara outra tentativa, que começa no próximo acionamento do botão 2.

O Edge usa a Microsoft Francisca quando ela aparece nas vozes disponíveis no navegador. O Chrome prioriza vozes brasileiras como Google português do Brasil, Maria ou Luciana e pode usar outra voz pt-BR disponível no aparelho. Use o botão de som no painel de feedbacks para desligar a leitura. A disponibilidade e o timbre dependem do sistema e do navegador.

## ESP32

Abra a pasta `esp(platformIO)` no PlatformIO, configure a rede e `SERVIDOR_URL` em `src/main.cpp`, compile para `esp32dev` e grave o firmware. Atualize servidor e firmware juntos. Cada evento identifica a equipe, o programa enviado e a execução iniciada pelo botão 2.

```sh
pio run
```

No terminal do servidor, procure “Execução iniciada” e “Execução encerrada”. A linha “Buscou o programa” registra apenas o download. Se o início for recusado, veja o motivo no terminal ou no Monitor Serial a 115200 baud.
