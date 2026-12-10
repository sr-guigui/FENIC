# LeiaLab V5

## Servidor e páginas

Use Python 3.10 ou superior. As páginas, o leitor de QR e o Sortable já estão na pasta da interface. Em um terminal na pasta `interface(aluno&professor)`, disponibilize `GROQ_API_KEY` nas variáveis do processo por meio das configurações de segredos do seu ambiente. Use `GROQ_MODEL` para selecionar outro modelo disponível na Groq com suporte a respostas JSON. O padrão é `llama-3.3-70b-versatile`.

```sh
python app_esp32.py
```

No computador do servidor, abra `http://localhost:5000/professor` para escolher um desafio e `http://localhost:5000/aluno` para montar o programa. Para usar câmera e microfone em outros aparelhos, use a porta HTTPS 5443 com um certificado aceito pelo navegador do aparelho. Em uma rede com saída restrita, conceda acesso a `api.groq.com` para o servidor. Use o servidor em uma rede local de confiança.

## Aula e feedback

1. O professor escolhe o desafio. A equipe monta o JSON e envia o programa. O servidor compara o comportamento previsto com os critérios do desafio, aceitando as soluções equivalentes previstas pela rubrica.
2. A Léia dá os parabéns ou diz “Quase lá”. Selecione a cor da equipe no ESP32 e aperte o botão 2 para executar. O resultado inicial compara a programação. A execução permite observar o que o robô fez fisicamente.
3. Ao chegar um evento de fim ou de parada da tentativa incorreta, o servidor envia à Groq o JSON compilado para o ESP32, o enunciado e o critério. A Groq escolhe um foco e, quando possível, o bloco a observar. A interface recebe uma pergunta de revisão sem a resposta do desafio. Se o serviço estiver indisponível, aparece uma dica local do mesmo desafio.

O Edge usa a Microsoft Francisca quando ela aparece nas vozes disponíveis no navegador. O Chrome prioriza vozes brasileiras como Google português do Brasil, Maria ou Luciana e pode usar outra voz pt-BR disponível no aparelho. Use o botão de som no painel de feedbacks para desligar a leitura. A disponibilidade e o timbre dependem do sistema e do navegador.

## ESP32

Abra a pasta `esp(platformIO)` no PlatformIO, configure a rede e `SERVIDOR_URL` em `src/main.cpp`, compile para `esp32dev` e grave o firmware. A V5 inclui a identificação da tentativa nos eventos de execução. Use o firmware desta pasta para que a dica seja associada ao programa que o robô acabou de executar.

```sh
pio run
```
