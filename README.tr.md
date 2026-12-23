# antigravity-cache-fix

[English](README.md)

Google Antigravity için `AGENTS.md` kuralına ihtiyaç duymadan arka plan komutları bitene kadar her `180` saniyede bir heartbeat zinciri kuran `PreToolUse` + `Stop` hook'u.

## Neden Kullanılır

Topluluk paylaşımlarında Antigravity oturumlarında prompt cache TTL süresinin yaklaşık 5 dakika olduğu belirtilir. Uzun bir test, build, lint veya deploy komutu bu pencereyi hiç bildirim üretmeden geçerse sonraki çağrı tüm konuşmayı soğuk cache üzerinden yeniden gönderir.

## Nasıl Çalışır (İki Katman, Komut Süresinden Bağımsız)

1. **`PreToolUse` (`run_command`)**: Antigravity'nin `overwrite` sözleşmesini kullanarak `NotificationTimeoutSeconds` eksik, geçersiz veya `HEARTBEAT_MAX_SEC` üstündeyse otomatik `180` yazar. Daemon çağrılarına (`IsDaemon: true`) ve `1..HEARTBEAT_MAX_SEC` aralığındaki geçerli değerlere dokunmaz.
2. **`Stop` (uyumaz, sonsuz döngüye girmez)**: `NotificationTimeoutSeconds` komut başına yalnızca bir kez tetiklendiği için platformda yerleşik tekrarlı interval yoktur. Arka planda bir komut hâlâ çalışırken (`fullyIdle: false`) önceki heartbeat tetiklenmiş ve `transcriptPath` içinde aktif bir `schedule` timer yoksa, `Stop` hook'u bir kez `decision: "continue"` döndürerek agent'ın `schedule(DurationSeconds=180, TimerCondition="<task-id>")` kurmasını ister.
   - `180` saniyeden önce biten kısa komutlarda hiç ek bildirim üretilmez.
   - Kullanıcıyı bekleyen boş turn'lerde (`fullyIdle: true`) ping atılmaz, kota harcanmaz.
   - 20 dakika veya daha uzun süren komutlarda bitene kadar her 3 dakikada bir yeni timer zincirlenir. Komut bittiğinde `TimerCondition` açık timer'ı iptal eder.
   - `continuationActive: true` kontrolü sonsuz döngüyü engeller.

## Kurulum

### Seçenek 1: Antigravity Eklentisi Olarak Kurulum (Önerilen)

Repoyu doğrudan Antigravity plugins dizinine klonlayın — global `~/.gemini/config/hooks.json` dosyasını elle düzenlemeniz gerekmez ve **Customizations → Plugins** ekranından canlı olarak açıp kapatabilirsiniz:

**macOS / Linux:**
```bash
git clone https://github.com/KilimcininKorOglu/antigravity-cache-fix.git ~/.gemini/config/plugins/antigravity-cache-fix
```

**Windows (PowerShell):**
```powershell
git clone https://github.com/KilimcininKorOglu/antigravity-cache-fix.git "$env:USERPROFILE\.gemini\config\plugins\antigravity-cache-fix"
```

### Seçenek 2: Manuel Kurulum

1. `heartbeat_hook.py` dosyasını Antigravity hooks dizinine kopyalayın:

```bash
mkdir -p ~/.gemini/config/hooks
cp heartbeat_hook.py ~/.gemini/config/hooks/heartbeat_hook.py
chmod +x ~/.gemini/config/hooks/heartbeat_hook.py
```

2. `~/.gemini/config/hooks.json` dosyasına hem `PreToolUse` hem `Stop` kayıtlarını ekleyin:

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
    ],
    "Stop": [
      {
        "type": "command",
        "command": "python3 ~/.gemini/config/hooks/heartbeat_hook.py",
        "timeout": 10
      }
    ]
  }
}
```

## Yapılandırma

| Seçenek / Değişken  | Varsayılan | Açıklama                                                                                                         |
|---------------------|------------|------------------------------------------------------------------------------------------------------------------|
| `--max-sec <sn>`    | `180`      | Tüm işletim sistemlerinde çalışan önerilen CLI bayrağı (`HEARTBEAT_MAX_SEC` değerini ezer). Geçersizse `180`.    |
| `HEARTBEAT_MAX_SEC` | `180`      | Heartbeat aralığı (saniye, pozitif tam sayı). Geçersiz veya pozitif olmayan değerler `180` olarak kabul edilir.  |

`~/.gemini/config/hooks.json` içinde özel değer vermek için (önerilen platformlar arası kullanım):

```json
"command": "python3 ~/.gemini/config/hooks/heartbeat_hook.py --max-sec 150"
```

> **Windows notu:** Antigravity Windows'ta hook komutlarını `cmd /c` ile çalıştırır; bu yüzden satır içi `HEARTBEAT_MAX_SEC=150 ...` sözdizimi çalışmaz ve `python3` genellikle Microsoft Store kısayoluna (`exit code 9009`) düşer. Windows'ta `python3` yerine `python` kullanın ve özel aralığı `--max-sec 150` bayrağıyla verin.

## Doğrulama

`PreToolUse` testi:

```bash
printf '%s' '{"hookEventName":"PreToolUse","toolCall":{"args":{"CommandLine":"make gate","NotificationTimeoutSeconds":300}}}' \
  | python3 ~/.gemini/config/hooks/heartbeat_hook.py
```

Beklenen çıktı:

```json
{"decision": "allow", "overwrite": {"NotificationTimeoutSeconds": 180}}
```

Daemon çağrısı testi:

```bash
printf '%s' '{"hookEventName":"PreToolUse","toolCall":{"args":{"CommandLine":"npm run dev","IsDaemon":true}}}' \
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

## Lisans

MIT. Ayrıntılar için [LICENSE](LICENSE) dosyasına bakın.
