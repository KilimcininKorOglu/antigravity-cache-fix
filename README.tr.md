# antigravity-cache-fix

[English](README.md)

Google Antigravity için `PreToolUse` hook'u. Daemon olmayan (`IsDaemon: true` dışındaki) tüm `run_command` çağrılarında `NotificationTimeoutSeconds` eksik, geçersiz veya sınırın üzerindeyse otomatik olarak `180` değerini enjekte eder.

## Neden Kullanılır

Topluluk paylaşımlarında Antigravity oturumlarında prompt cache TTL süresinin yaklaşık 5 dakika olduğu belirtilir. Uzun bir test, build, lint veya deploy komutu arka planda bu süreden uzun çalışıp hiç bildirim üretmezse, sonraki çağrıda tüm konuşma context'i soğuk cache üzerinden yeniden gönderilir.

Bu hook, Antigravity'nin `PreToolUse` `overwrite` sözleşmesini kullanarak modelin elle `NotificationTimeoutSeconds` vermesini beklemeden 180 saniyelik heartbeat ayarını garanti eder.

Not: Süre dolmadan biten komutlarda ek bildirim üretilmez. Yalnızca 180 saniyeden uzun süren aktif komutlarda tetiklenir.

## Ne Yapar

- Her `run_command` çağrısını çalışmadan önce denetler.
- Daemon çağrılarına (`IsDaemon: true`) dokunmaz.
- `1..HEARTBEAT_MAX_SEC` aralığındaki geçerli değerleri olduğu gibi bırakır.
- Eksik, `0`, negatif, `bool`, sayısal olmayan veya `HEARTBEAT_MAX_SEC` üstündeki `NotificationTimeoutSeconds` değerlerini `HEARTBEAT_MAX_SEC` (varsayılan `180`) olarak günceller.
- Boş veya bozuk JSON girdisinde `{"decision": "allow"}` döndürerek fail-open çalışır.
- Yalnızca Python 3 standart kütüphanesini kullanır.

## Önemli Sınır

`NotificationTimeoutSeconds` her `run_command` için bir kez tetiklenir. 6 dakikadan uzun süren komutlarda bu hook'u `AGENTS.md` içindeki bir takip kuralıyla birlikte kullanın: bildirim geldiğinde ilerleme bir kez kontrol edilir ve gerekirse `schedule` (`DurationSeconds: 180`, `TimerCondition: "<task-id>"`) kurulur.

Turn bittikten sonra kullanıcıyı beklerken (boşta) 180 saniyelik timer **kurmayın**. Boşta sürekli uyanmak gereksiz API çağrısı ve kota harcar.

## Kurulum

1. `heartbeat_hook.py` dosyasını Antigravity hooks dizinine kopyalayın:

```bash
mkdir -p ~/.gemini/config/hooks
cp heartbeat_hook.py ~/.gemini/config/hooks/heartbeat_hook.py
chmod +x ~/.gemini/config/hooks/heartbeat_hook.py
```

2. `~/.gemini/config/hooks.json` dosyasına şu kaydı ekleyin:

```json
{
  "cache-heartbeat": {
    "PreToolUse": [
      {
        "matcher": "run_command",
        "hooks": [
          {
            "type": "command",
            "command": "python3 ~/.gemini/config/hooks/heartbeat_hook.py",
            "timeout": 5
          }
        ]
      }
    ]
  }
}
```

3. İsteğe bağlı olarak 6 dakikayı aşan komutlar için `~/.gemini/AGENTS.md` dosyasının başına şu bölümü ekleyin:

```markdown
## Prompt Cache Heartbeat

- When running any long command, test suite, build, or deployment in the background, keep `NotificationTimeoutSeconds: 180`.
- If the command is still running after the 180-second notification fires, check progress once and set a follow-up `schedule` timer (`DurationSeconds: 180`, `TimerCondition: "<task-id>"`) until it finishes. Never use a shell `sleep` command as a timer.
```

## Yapılandırma

| Ortam değişkeni     | Varsayılan | Açıklama                                                                                                                                         |
|---------------------|------------|--------------------------------------------------------------------------------------------------------------------------------------------------|
| `HEARTBEAT_MAX_SEC` | `180`      | İzin verilen en yüksek `NotificationTimeoutSeconds` değeri (pozitif tam sayı). Geçersiz veya pozitif olmayan değerler `180` olarak kabul edilir. |

`~/.gemini/config/hooks.json` içinde özel değer vermek için:

```json
"command": "HEARTBEAT_MAX_SEC=150 python3 ~/.gemini/config/hooks/heartbeat_hook.py"
```

## Doğrulama

Yerelde test etmek için:

```bash
printf '%s' '{"toolCall":{"args":{"CommandLine":"make gate","NotificationTimeoutSeconds":300}}}' \
  | python3 ~/.gemini/config/hooks/heartbeat_hook.py
```

Beklenen çıktı:

```json
{"decision": "allow", "overwrite": {"NotificationTimeoutSeconds": 180}}
```

Daemon çağrısı testi:

```bash
printf '%s' '{"toolCall":{"args":{"CommandLine":"npm run dev","IsDaemon":true}}}' \
  | python3 ~/.gemini/config/hooks/heartbeat_hook.py
```

Beklenen çıktı:

```json
{"decision": "allow"}
```

Hook Antigravity içinde çalıştığında argüman değiştirilen araç çıktısının başında şu bilgi görünür:

```text
A pre-tool hook changed the arguments of this tool call before it ran. Changed: NotificationTimeoutSeconds.
```

## Mevcut `PreToolUse` Hook'una Birleştirme

`run_command` için zaten bir Python `PreToolUse` hook'unuz varsa `read_max_heartbeat_sec()` ve `heartbeat_overwrite()` fonksiyonlarını o dosyaya taşıyıp `"overwrite"` alanını yalnızca `"decision": "allow"` dönerken ekleyin.

## Lisans

MIT. Ayrıntılar için [LICENSE](LICENSE) dosyasına bakın.
