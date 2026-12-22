# ReaAAF: import ed export AAF per REAPER (gratis, open source)

ReaAAF è un'estensione per REAPER che:

- **apre i file `.aaf` come progetti**: `.aaf` compare tra i formati di *File › Apri progetto* e l'import parte da solo quando apri un AAF. In più c'è la voce *File › Import AAF…* (la trovi anche nel menu *Extensions*);
- **esporta il progetto in AAF** con la voce *File › Export project as AAF…* (la trovi anche nella lista Azioni, assegnabile a una scorciatoia).

Il lavoro sull'AAF lo fa [pyaaf2](https://github.com/markreidvfx/pyaaf2), una libreria MIT che legge e scrive AAF senza l'SDK AAF.

## Installazione (Windows)

### Con ReaPack (consigliata)
Serve [ReaPack](https://reapack.com).
1. In REAPER: *Extensions › ReaPack › Import repositories…*
2. Incolla `https://github.com/Gimmick-Studio/ReaAAF/raw/main/index.xml` e conferma.
3. *Extensions › ReaPack › Browse packages*, cerca **ReaAAF**, tasto destro › *Install*, poi *Apply*.
4. Riavvia REAPER.

### Pacchetto completo (non serve Python)
1. Scarica `ReaAAF-windows-x64.zip` dagli *Artifacts* o dalle *Releases* della build GitHub Actions.
2. In REAPER: *Options › Show REAPER resource path in explorer/finder*.
3. Copia il contenuto di `UserPlugins` dello zip nella cartella `UserPlugins` di REAPER. Devi ottenere:
   ```
   UserPlugins\reaper_reaaaf-x64.dll
   UserPlugins\reaaaf\reaaaf.exe   (+ la cartella _internal)
   ```
4. Riavvia REAPER.

### Anteprima (con Python installato)
Il pacchetto `ReaAAF-windows-preview.zip` contiene la DLL e il convertitore in Python:
1. Installa Python 3 da python.org (spunta “Add python to PATH”).
2. Apri un terminale ed esegui: `pip install pyaaf2 numpy`
3. Copia `UserPlugins` dello zip dentro `UserPlugins` di REAPER (`UserPlugins\reaper_reaaaf-x64.dll` e `UserPlugins\reaaaf\tool\...`).
4. Riavvia REAPER.

## Uso

### Import
- **Nuovo progetto:** usa *File › Apri progetto* e scegli un `.aaf`; l'import parte da solo.
- **Finestra di import:** *File › Import AAF…* apre una finestra con tre opzioni:
  - **Destinazione:** nuovo progetto, oppure *progetto corrente* (aggiunge tracce e marker, con un solo passaggio di annulla);
  - **Posizione** (solo progetto corrente): *per timecode* (l'AAF va al suo timecode rispetto all'inizio del progetto) oppure *al cursore*;
  - **Unisci coppie L/R** in tracce stereo quando puntano allo stesso file;
  - **Ignora le tracce video dell'AAF**: utile quando l'AAF contiene tutto il montaggio camera (centinaia di clip che rallentano REAPER);
  - **Importa un file video**: dopo OK scegli un video (per esempio il riferimento MP4 che ti hanno dato a parte), che va su una traccia «Video» in cima, allineato all'inizio della timeline dell'AAF (o al cursore);
  - **Ignora l'audio di quel file video**: l'immagine resta, l'audio di guida viene azzerato.
- **Cosa viene importato:** clip, offset, fade e crossfade (con la forma della curva quando l'AAF la indica), clip gain (anche variabile, come inviluppo di volume della take), fase invertita, clip disabilitate (come item mutati), volume e pan di traccia (statici o automazione), mute e solo di traccia, marker con colore, timecode di inizio. Se una coppia L/R viene unita in traccia stereo, la differenza di livello tra i canali diventa pan (bilanciamento).
- **Clip multicanale** (Resolve, Premiere, export multicanale di Pro Tools) diventano item stereo/multicanale. Se i canali stanno in file mono separati, vengono uniti in un WAV interleaved nella cartella `<nome AAF> Media` (*Combine Split Mono*). Lo stesso vale per le coppie di tracce `.L`/`.R` o `.A1`/`.A2` con montaggio identico.
- **Pan delle clip** (stile Pro Tools) diventa pan di take o inviluppo di pan della take.
- **Effetti renderizzati** da Media Composer (EQ, AudioSuite): se l'AAF contiene il media renderizzato, si usa quello.
- **Regioni:** i marker con durata diventano regioni.
- **Video:** le tracce video dell'AAF diventano tracce video in cima al progetto, con gli item collegati al file video (MOV, MP4, MXF…). Il video incorporato nell'AAF non viene importato.
- **Media:**
  - i media **embedded** vengono estratti in WAV nella cartella `<nome AAF> Media`;
  - i media **linked** vengono cercati nel percorso scritto nell'AAF e, se lì non ci sono, per nome nella cartella dell'AAF e nelle sottocartelle;
  - gli MXF OP-Atom di Avid vengono convertiti in WAV (funzione *sperimentale*).
- **Dopo un'apertura come nuovo progetto salva con *File › Salva progetto con nome…* in `.rpp`.**

### Export
*File › Export project as AAF…* apre la finestra delle opzioni (che ricorda le ultime scelte):

| Opzione | Note |
|---|---|
| **Media: Link** | L'AAF punta ai tuoi WAV originali (anche polifonici). Il più veloce. |
| **Media: Copy as mono WAV** | Copia in `<nome AAF> Media` solo i canali e i tratti usati (più le handle) come WAV mono, conservando il timecode BWF. **Consigliato per Pro Tools.** |
| **Media: Embed** | Audio dentro l'AAF (PCM 16/24 bit, mono per canale, solo i tratti usati più le handle). |
| **Edit rate** | *Samples* = precisione al campione; *Video frames* = posizioni al fotogramma (stile Avid). |
| **Stereo / multichannel** | *Split* = ogni canale su una traccia AAF mono (come Pro Tools e Avid); *Multichannel clips* = una clip stereo/multicanale (AudioChannelCombiner, come Resolve e Premiere). |
| **Mix automation** | *On tracks* = automazione di traccia AAF (lo standard; Resolve/Fairlight); *On clips* = volume e pan di traccia scritti nel clip gain e nel pan delle clip (come fa Media Composer, ed è quello che legge Pro Tools). |
| **Handles** | Secondi di audio in più prima e dopo ogni tratto usato (copie mono, embed, render). |
| **Render** | REAPER converte in WAV quello che l'AAF non sa descrivere: MP3, FLAC, OGG, l'audio dei video, item con playrate ≠ 1, reverse, sezioni, loop, **fase invertita** (incorporata nel WAV). |
| **Automazioni** | Volume di traccia (fader × inviluppo × inviluppo di mute × cartelle padre), pan di traccia e di take, inviluppo di volume della take come clip gain variabile. |
| **Marker** | Marker con il loro colore, regioni (marker con durata) e take marker. |
| **Item mutati** | Esportati come clip *disabilitate* (il formato usato da Avid e Resolve) oppure saltati. |
| **Solo tracce selezionate** | |
| **Video** | Le tracce con item video diventano tracce video dell'AAF, **collegate** al file video originale (non incorporate). |
| **Audio dei video** | Spento di default: l'audio di guida dei file video non viene esportato. |

I render avvengono in background su una copia privata delle sorgenti, con l'avanzamento nella console: REAPER resta utilizzabile. L'export parte da una copia temporanea del progetto, quindi il tuo `.rpp` non viene toccato. La scrittura dell'AAF avviene in background e alla fine compare un riepilogo; i dettagli sono nella console ReaScript.

**Come vengono tradotte le tracce:** le tracce stereo diventano due tracce AAF `Nome.L` / `Nome.R`, quelle multicanale `Nome.1…n`. Se in una traccia ci sono item di larghezze diverse, quelli minoritari vanno in `Nome 2ch`… Gli item che si sovrappongono più di un crossfade vanno in `Nome alt1`, `alt2`…

**Come vengono tradotti pan, fade e mute:**
- *Pan, tracce mono:* il pan va sulla traccia AAF. Il pan della take viene sommato al pan di traccia per la durata della clip, perché lo standard AAF prevede solo pan di traccia.
- *Pan, tracce stereo:* le due tracce `.L` / `.R` sono panpottate tutto a sinistra e tutto a destra; il bilanciamento (di traccia e di take) diventa una differenza di livello tra i due canali.
- *Pan, tracce con più di 2 canali:* il pan non viene esportato.
- *Forma dei fade:* lineare → Linear, curve "veloci all'inizio" → Log, "veloci alla fine" → Power, a S → BSpline. È un'approssimazione: ogni programma disegna queste curve a modo suo.
- *Mute e solo di traccia:* usano gli attributi di Avid/Resolve. Una traccia dentro una cartella mutata risulta mutata e ne eredita il volume.
- *Lane fisse (REAPER 7):* viene esportata solo la lane che suona.
- *Curvatura dei fade (REAPER 7):* un fade lineare piegato con la maniglia di curvatura viene esportato come curva Log o Power.

**Video in export:** ogni traccia REAPER con item video diventa una traccia video dell'AAF che punta al file originale. Risoluzione, fps e durata si leggono dall'intestazione del MOV/MP4 (oppure con ffprobe, se è installato); gli MXF vengono collegati con i loro metadati. Pro Tools Studio legge una sola clip video, Pro Tools Ultimate fino a 64 tracce video.

**Cosa resta fuori, perché l'AAF non ha un modo standard per descriverlo:** FX, EQ e plugin con le loro automazioni, send e routing (dei bus vengono riportati solo volume e mute delle cartelle), colori delle tracce, MIDI.

## Consigli per gli altri programmi
| Destinazione | Media | Edit rate | Stereo | Automazioni |
|---|---|---|---|---|
| **Pro Tools** | Copy as mono WAV | Samples | Split | On clips |
| **Media Composer** | Embed (i WAV linked entrano offline) | Video frames | Split | On clips (Media Composer legge mute/solo, non clip gain/pan) |
| **DaVinci Resolve / Fairlight** | Link o Copy as mono WAV (Resolve non gestisce bene gli AAF embedded) | Samples | Multichannel clips | On tracks |
| **Premiere / Audition** | Link | Samples | Multichannel clips | On tracks |

Le tracce e le regole di questa tabella seguono quello che fanno i convertitori commerciali (AATranslator2) per gli stessi programmi.

> Stato dei test: gli AAF prodotti vengono riletti con pyaaf2, con l'importer di ReaAAF e con l'adapter AAF di OpenTimelineIO, e l'estensione è stata provata in un REAPER simulato. **Non è ancora stata provata nel vero REAPER né in Pro Tools, Resolve o Media Composer.** La checklist è in [TESTING.md](TESTING.md).

## Riga di comando
Il convertitore funziona anche senza REAPER:
```
reaaaf export progetto.rpp uscita.aaf --media mono --fps 25 --handles 2
reaaaf import file.aaf progetto.rpp
reaaaf import file.aaf - --place-at 10      # stampa l'RPP con l'AAF spostato a 10 s
```
Opzioni: `reaaaf export -h`.

## Compilare
```
cmake -S extension -B build -DREAPER_SDK=<reaper-sdk>/sdk -DWDL_ROOT=<WDL>
cmake --build build --config Release
pip install -r tool/requirements.txt pyinstaller
pyinstaller --onedir --name reaaaf --paths tool --collect-submodules aaf2 tool/reaaaf_main.py
```
Il workflow `.github/workflows/build.yml` fa tutto da solo su Windows e macOS a ogni push.

## Licenza
MIT. Usa pyaaf2 (MIT), numpy (BSD), REAPER SDK e WDL (Cockos).
