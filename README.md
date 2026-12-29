# Kursstatistik

En enkel webbsida med statistik över hur guld, olja, koppar, silver, OMXS30 och Nvidia har rört sig under dagen. Sidan uppdateras automatiskt flera gånger per handelsdag med GitHub Actions.

Statistiken visar vad som har hänt tidigare. Den är inte rådgivning och ingen prognos.

## Kom igång

1. Logga in på GitHub och skapa ett nytt repository. Välj **Public** och låt det vara tomt (kryssa inte i README).
2. Ladda upp alla filer från den här mappen, även den dolda mappen `.github`.
   - På datorn: välj **Add file**, sedan **Upload files**, och dra in alla filer och mappar. Kontrollera att `.github/workflows/update.yml` finns med i listan innan du sparar.
   - Om den dolda mappen inte syns: skapa den manuellt med **Add file**, **Create new file**, skriv `.github/workflows/update.yml` som namn och klistra in innehållet från filen.
   - Spara med **Commit changes** till grenen `main`.
3. Slå på webbsidan: gå till **Settings**, sedan **Pages**. Under **Build and deployment**, vid **Source**, välj **GitHub Actions**. Välj inte **Deploy from a branch**, för då uppdateras inte sidan automatiskt.
4. Tillåt att automatiken sparar data: gå till **Settings**, sedan **Actions**, sedan **General**. Under **Workflow permissions**, välj **Read and write permissions** och spara.
5. Kör uppdateringen en gång för hand: gå till fliken **Actions**, välj **Uppdatera kursstatistik**, klicka **Run workflow** och sedan **Run workflow** igen. Om Actions frågar, aktivera workflows först.
6. Efter någon minut finns sidan på adressen som visas under **Settings**, **Pages**, till exempel `https://DITT-NAMN.github.io/REPOSITORY/`. Öppna den i mobilen.

## Så fungerar det

- `scripts/update.py` hämtar kurser från Yahoo Finance, lägger till dem i historiken i `data/history/` och skriver `docs/data/stats.json` som sidan läser.
- Historiken sparas i repositoryt och växer med tiden, även bortom de 60 dagar som Yahoo ger för 5-minuterskurser.
- `data/signal_log.json.gz` är signalloggen. Varje dags signaler sparas och rättas automatiskt när dagen är slut.
- Om en hämtning misslyckas behålls tidigare data och felet visas på sidan.
- Knappen **Kopiera till AI** kopierar en färdig text med statistiken för vald tillgång. Klistra in den i en gratis AI-tjänst och bifoga din skärmdump. **Ladda ner som fil** sparar samma text som fil.
- **Min handelslogg** sparas bara i din egen webbläsare. Den hamnar aldrig i repositoryt. Exportera en kopia ibland.

## Tider

Uppdateringen körs måndag till fredag enligt svensk tid (Europe/Stockholm), på både vinter och sommar:

- Var 15:e minut från 08:30 till 11:00 och från 14:30 till 16:15.
- Dessutom 07:00, 08:00, 11:30, 12:00, 13:00, 14:00, 14:15, 16:45, 17:45, 18:00, 19:00, 20:00, 21:30, 22:30 och 23:30.

GitHub kan starta körningar lite sent. GitHub kan också stänga av schemalagda körningar i ett publikt repository om det inte har haft någon aktivitet på 60 dagar. Då räcker det att slå på dem igen under **Actions**.

## Köra själv på en dator

Python 3 behövs, inga extra paket.

    python3 scripts/update.py
