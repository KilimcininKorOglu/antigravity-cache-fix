# antigravity-cache-fix

[English](README.md)

Google Antigravity için bir `PreToolUse` ve `Stop` hook'u. Arka planda bir komut çalışırken, komut bitene kadar oturumu her `180` saniyede bir uyandırır. Böylece prompt cache soğumaz. `AGENTS.md` dosyasına kural eklemeniz gerekmez.

## Neden Gerekli

Topluluk paylaşımlarına göre Antigravity oturumlarında prompt cache TTL süresi yaklaşık 5 dakikadır. Bir test, build, lint veya deploy komutu bu süreyi oturumu uyandırmadan aşarsa, sonraki çağrı tüm konuşmayı soğuk cache ile yeniden gönderir.

## Nasıl Çalışır

`NotificationTimeoutSeconds` komut başına yalnızca bir kez tetiklenir ve Antigravity'de yerleşik bir tekrar aralığı yoktur. Bu nedenle hook iki katmanda çalışır.

1. **`PreToolUse` ilk uyandırmayı ayarlar.** `run_command` çağrılarında `NotificationTimeoutSeconds` eksik, geçersiz veya aralıktan uzunsa hook bu değeri `180` yapar. Daha kısa ve geçerli bir değere dokunmaz.
2. **`Stop` sonraki uyandırmaları ayarlar.** Agent durmak üzereyken hook transcript'i okur. Bir komut hâlâ çalışıyorsa, son uyandırması tetiklendiyse ve açık bir timer yoksa, agent'tan `schedule(DurationSeconds=180, TimerCondition="<task-id>")` çağrısını yapmasını ister. Bu, komut bitene kadar tekrarlanır.

```mermaid
flowchart TD
    start(["Agent run_command çağırır"]) --> daemon{"IsDaemon: true mu?"}
    daemon -->|Evet| none(["Heartbeat kurulmaz"])
    daemon -->|Hayır| first["PreToolUse hook'u ilk uyandırmayı 180 saniyeye ayarlar (daha kısa ve geçerli değeri korur)"]
    first --> wait{"Hangisi önce olur?"}
    wait -->|"Komut biter"| done(["Bitti, ek uyandırma olmaz"])
    wait -->|"Uyandırma tetiklenir"| wake["Oturum uyanır, cache sıcak kalır"]
    wake --> check{"Stop hook'u: komut hâlâ çalışıyor ve açık timer yok mu?"}
    check -->|Hayır| rest(["Agent durur, yeni timer kurulmaz"])
    check -->|Evet| timer["Hook, agent'tan schedule(180s, TimerCondition=task-id) çağrısını ister"]
    timer --> wait
```

Bunun pratikteki karşılığı:

- `180` saniye içinde biten komutlar ek bir uyandırmaya neden olmaz.
- Birden fazla komut birlikte çalışırken tek timer hepsine yeter. Timer'ın beklediği komut önce biterse, hook başka bir komutun ihtiyacı olduğunda yeni timer ister.
- Dev server gibi daemon çağrıları (`IsDaemon: true`) ve iptal edilen komutlar için heartbeat kurulmaz.
- Oturum yalnızca sizden yanıt beklerken (`fullyIdle: true`) uyandırılmaz, kota boşa harcanmaz.
- Hook beklemez ve sürekli kontrol yapmaz. Her duruşta en fazla bir kez istekte bulunur, bu nedenle sonsuz döngüye neden olmaz.

## Kurulum

Python 3.10 veya daha yeni bir sürüm gerekir. Hook'un başka bağımlılığı yoktur.

İki seçenekten yalnızca birini kullanın. İkisi birlikte kurulursa hook iki kez kaydedilir.

### Seçenek 1: Antigravity Plugin'i (Önerilen)

Repoyu Antigravity'nin plugins dizinine klonlayın. `~/.gemini/config/hooks.json` dosyasını düzenlemeniz gerekmez. Plugin'i **Customizations → Plugins** ekranından açıp kapatabilirsiniz.

**macOS / Linux:**

```bash
git clone https://github.com/KilimcininKorOglu/antigravity-cache-fix.git ~/.gemini/config/plugins/antigravity-cache-fix
```

**Windows (PowerShell):**

```powershell
git clone https://github.com/KilimcininKorOglu/antigravity-cache-fix.git "$env:USERPROFILE\.gemini\config\plugins\antigravity-cache-fix"
```

Güncellemek için bu dizinde `git pull` çalıştırın.

### Seçenek 2: Manuel Kurulum

1. `heartbeat_hook.py` dosyasını Antigravity'nin hooks dizinine kopyalayın:

```bash
mkdir -p ~/.gemini/config/hooks
cp heartbeat_hook.py ~/.gemini/config/hooks/heartbeat_hook.py
```

2. `~/.gemini/config/hooks.json` dosyasına `PreToolUse` ve `Stop` kayıtlarını ekleyin:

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

Güncellemek için yeni `heartbeat_hook.py` dosyasını eskisinin üzerine kopyalayın.

## Yapılandırma

Varsayılan aralık `180` saniyedir. Geçersiz bir değer verilirse de `180` kullanılır.

| Seçenek             | Açıklama                                                                                              |
|---------------------|-------------------------------------------------------------------------------------------------------|
| `--max-sec <sn>`    | Saniye olarak aralık. Tüm işletim sistemlerinde çalışır ve `HEARTBEAT_MAX_SEC` değerinin önüne geçer. |
| `HEARTBEAT_MAX_SEC` | Aynı aralığın ortam değişkeni hali.                                                                   |

İki katmanın aynı aralığı kullanması için flag'i hem `PreToolUse` hem `Stop` komutuna ekleyin.

Plugin kurulumunda, klonlanan dizindeki `hooks.json` dosyasında:

```json
"command": "[ -d / ] && python3 ./heartbeat_hook.py --max-sec 150 || python ./heartbeat_hook.py --max-sec 150"
```

Manuel kurulumda, `~/.gemini/config/hooks.json` dosyasında:

```json
"command": "python3 ~/.gemini/config/hooks/heartbeat_hook.py --max-sec 150"
```

> **Windows'ta manuel kurulum:** Antigravity hook komutlarını `cmd /c` ile çalıştırır. `python3` yerine `python` kullanın, çünkü `python3` çoğu zaman Microsoft Store kısayolunu açar (`exit code 9009`). Aralığı `--max-sec` ile verin, çünkü `HEARTBEAT_MAX_SEC=150 ...` yazımı `cmd` içinde çalışmaz. Plugin doğru Python komutunu kendisi seçer.

## Doğrulama

Antigravity CLI'da `/hooks` komutu etkin hook'ları listeler.

Script'in kendisini denemek için bu komutları `heartbeat_hook.py` dosyasının bulunduğu dizinde çalıştırın.

Süresi aralıktan uzun bir komut:

```bash
printf '%s' '{"hookEventName":"PreToolUse","toolCall":{"args":{"CommandLine":"make gate","NotificationTimeoutSeconds":300}}}' \
  | python3 heartbeat_hook.py
```

Beklenen çıktı:

```json
{"decision": "allow", "overwrite": {"NotificationTimeoutSeconds": 180}}
```

Bir daemon çağrısı:

```bash
printf '%s' '{"hookEventName":"PreToolUse","toolCall":{"args":{"CommandLine":"npm run dev","IsDaemon":true}}}' \
  | python3 heartbeat_hook.py
```

Beklenen çıktı:

```json
{"decision": "allow"}
```

Oturum içinde Antigravity, hook'un değiştirdiği her komutun çıktısına şu satırı ekler:

```text
A pre-tool hook changed the arguments of this tool call before it ran. Changed: NotificationTimeoutSeconds.
```

## Geliştirme

Testler için yalnızca Python yeterlidir. CI, testleri Linux, macOS ve Windows'ta çalıştırır. Cyclomatic complexity değeri 10'u aşan fonksiyonları da reddeder.

```bash
python3 -m unittest discover -s tests
lizard -C 10 -w heartbeat_hook.py tests
```

## Lisans

MIT. Ayrıntılar için [LICENSE](LICENSE) dosyasına bakın.
