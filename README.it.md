# ReaAAF

[English](README.md) · **Italiano**

**Import ed export AAF per REAPER, gratis e open source.**

ReaAAF apre in REAPER gli AAF che arrivano dal montaggio (Premiere, DaVinci Resolve, Media Composer, Pro Tools) ed esporta i progetti REAPER in AAF.

> **Versione beta, per Windows a 64 bit.** Lavora su copie dei tuoi progetti e segnala i problemi nelle [Issues](https://github.com/Gimmick-Studio/ReaAAF/issues).

| Import | Export |
|:---:|:---:|
| ![Finestra Import AAF](docs/import.png) | ![Finestra Export AAF](docs/export.png) |

**Indice:** [Installazione](#installazione) · [Uso rapido](#uso-rapido) · [Import](#import) · [Export](#export) · [Impostazioni per programma](#impostazioni-consigliate-per-programma) · [Limiti](#cosa-non-passa) · [Stato dei test](#stato-dei-test) · [Per sviluppatori](#per-sviluppatori)

[![Offrimi un caffè su Ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/U3P12CW9Q2)

## Installazione

### Con ReaPack (consigliata)

Copia questo link:

```
https://github.com/Gimmick-Studio/ReaAAF/raw/main/index.xml
```

1. Se non ce l'hai, installa [ReaPack](https://reapack.com).
2. In REAPER apri *Extensions › ReaPack › Import repositories…*, incolla il link e conferma.
3. Apri *Extensions › ReaPack › Browse packages* e cerca **ReaAAF**.
4. Tasto destro › *Install*, poi *Apply*.
5. Riavvia REAPER.

### A mano

1. Scarica `ReaAAF-windows-x64.zip` dalla pagina [Releases](https://github.com/Gimmick-Studio/ReaAAF/releases).
2. In REAPER apri *Options › Show REAPER resource path in explorer/finder* e poi chiudi REAPER.
3. Copia il contenuto della cartella `UserPlugins` dello zip dentro la cartella `UserPlugins` di REAPER.
4. Riapri REAPER.

In entrambi i casi non serve installare Python.

## Uso rapido

| Vuoi… | Fai così |
|---|---|
| Aprire un AAF come nuovo progetto | *File › Apri progetto* e scegli il file `.aaf` |
| Importare un AAF scegliendo le opzioni | *File › Import AAF…* |
| Esportare il progetto in AAF | *File › Export project as AAF…* |

Le due voci AAF sono anche nel menu *Extensions* e nella lista delle azioni (tasto `?`, cerca «ReaAAF»), dove puoi assegnare una scorciatoia.

Dopo aver aperto un AAF come nuovo progetto, salvalo con *File › Salva progetto con nome…* in formato `.rpp`.

## Import

### Opzioni della finestra

| Opzione | Cosa fa |
|---|---|
| **Destination** | *New project* apre un progetto nuovo. *Current project* aggiunge tracce e marker a quello aperto, con un solo passaggio di annulla. |
| **Position** | Solo per il progetto corrente: al timecode dell'AAF oppure al cursore. |
| **Join L/R mono pairs into stereo tracks** | Unisce in una traccia stereo le coppie sinistra/destra. |
| **Ignore the video tracks of the AAF** | Importa solo l'audio. Utile quando l'AAF contiene centinaia di clip della camera, che rallentano REAPER. |
| **Import a video file** | Dopo OK scegli un video, per esempio il riferimento MP4 ricevuto a parte. Va su una traccia «Video» in cima, allineato all'inizio dell'AAF o al cursore. |
| **Ignore the audio of that video file** | Tiene l'immagine e azzera l'audio di quel video. |

### Cosa viene importato

| Elemento | In REAPER diventa |
|---|---|
| Clip | Item con posizione, durata e offset |
| Fade e crossfade | Fade e crossfade, con la forma della curva se l'AAF la indica |
| Clip gain | Volume dell'item; se è variabile, inviluppo di volume della take |
| Pan delle clip | Pan o inviluppo di pan della take |
| Volume e pan di traccia | Valori fissi o automazione |
| Mute e solo di traccia | Mute e solo |
| Fase invertita | Fase invertita |
| Clip disabilitate | Item mutati |
| Clip stereo e multicanale | Item stereo o multicanale; i canali in file mono separati vengono uniti in un solo WAV |
| Marker | Marker con il loro colore; quelli con una durata diventano regioni |
| Timecode | Inizio del progetto (progetto nuovo) |
| Frame rate | Frame rate del progetto, anche se importi in quello aperto |
| Tracce video | Tracce video in cima, collegate ai file originali |
| Effetti renderizzati di Media Composer | L'audio già elaborato, se è presente nell'AAF |

### Dove cerca i file audio

| Tipo di media | Comportamento |
|---|---|
| **Embedded** | Estratto in WAV nella cartella `<nome AAF> Media` |
| **Linked** | Cercato nel percorso scritto nell'AAF, poi per nome nella cartella dell'AAF e nelle sottocartelle |
| **MXF di Avid** | Convertito in WAV (sperimentale) |
| **Video incorporato nell'AAF** | Non importato |

## Export

### Opzioni della finestra

| Opzione | Scelte | Quando serve |
|---|---|---|
| **Media** | *Link original WAV files* | L'AAF punta ai tuoi file. È il più veloce. |
| | *Copy as mono WAV files* | Copia in `<nome AAF> Media` solo le parti usate, in mono e con il timecode BWF. |
| | *Embed audio in the AAF* | Tutto l'audio dentro un unico file AAF. |
| **Edit rate** | *Samples* | Posizioni precise al campione. |
| | *Video frames* | Posizioni al fotogramma, come in Avid. |
| **Stereo / multichannel** | *Split into mono tracks* | Ogni canale su una traccia mono. |
| | *Multichannel clips* | Una sola clip stereo o multicanale. |
| **Mix automation written** | *On tracks* | Automazione di traccia, lo standard AAF. |
| | *On clips* | Volume e pan di traccia scritti nelle clip. |
| **Handles** | Secondi | Audio in più prima e dopo ogni clip, quando i file vengono copiati, incorporati o renderizzati. |
| **Render items AAF cannot describe** | Sì / No | Converte in WAV ciò che l'AAF non sa descrivere: MP3, FLAC, OGG, velocità modificata, reverse, loop, fase invertita. |
| **Export volume / pan automation…** | Sì / No | Automazioni di volume e pan e inviluppi di clip gain. |
| **Export markers, regions and take markers** | Sì / No | Marker, regioni e take marker. |
| **Include muted items** | Sì / No | Li esporta come clip disabilitate invece di saltarli. |
| **Only selected tracks** | Sì / No | Esporta solo le tracce selezionate. |
| **Include video tracks** | Sì / No | Tracce video collegate ai file originali, non incorporate. |
| **Also export the audio of video items** | Sì / No | Esporta anche l'audio dei file video. |

La finestra ricorda le ultime scelte. L'export parte da una copia temporanea del progetto: il tuo `.rpp` non viene toccato.

### Come viene tradotto il progetto

| In REAPER | Nell'AAF |
|---|---|
| Traccia stereo (con *Split*) | Due tracce, `Nome.L` e `Nome.R` |
| Traccia multicanale (con *Split*) | `Nome.1`, `Nome.2`, … |
| Item sovrapposti oltre il crossfade | Tracce aggiuntive `Nome alt1`, `alt2`, … |
| Item di larghezza diversa nella stessa traccia | Tracce aggiuntive, per esempio `Nome 2ch` |
| Volume di traccia | Fader, inviluppo, mute e volume delle cartelle, combinati |
| Pan di una traccia mono | Pan della traccia AAF, sommato a quello della take |
| Bilanciamento di una traccia stereo | Differenza di livello tra i due canali |
| Fade lineare | Linear |
| Fade veloce all'inizio / alla fine | Log / Power |
| Fade a S | BSpline |
| Lane fisse (REAPER 7) | Solo la lane che suona |
| Traccia con item video | Traccia video collegata al file originale |

Le curve dei fade sono un'approssimazione, perché ogni programma le disegna a modo suo.

## Impostazioni consigliate per programma

| Destinazione | Media | Edit rate | Stereo | Automazione |
|---|---|---|---|---|
| **Pro Tools** | Copy as mono WAV | Samples | Split | On clips |
| **Media Composer** | Embed | Video frames | Split | On clips |
| **DaVinci Resolve / Fairlight** | Link o Copy as mono WAV | Video frames | Multichannel clips | On tracks |
| **Premiere / Audition** | Link | Samples | Multichannel clips | On tracks |

Sono punti di partenza ricavati dalla documentazione dei formati, non ancora verificati in ognuno di questi programmi.

## Cosa non passa

L'AAF non ha un modo standard per descrivere questi elementi:

| Elemento | Note |
|---|---|
| FX, EQ, plug-in e loro automazioni | Fai il render dell'item o della traccia prima di esportare |
| Send e routing | Dei bus restano solo volume e mute delle cartelle |
| Pan di tracce con più di 2 canali | Non esportato |
| Colori delle tracce | Non esportati |
| MIDI | Non esportato |
| Dissolvenze video | Esportate come stacchi |

## Stato dei test

| Prova | Stato |
|---|---|
| Import in REAPER di un AAF di Premiere | Provato |
| Export da REAPER e confronto con l'AAF di partenza | Provato |
| Export e import automatici a ogni build | Attivi |
| Installazione da ReaPack su Windows | Provato |
| AAF esportati aperti in DaVinci Resolve | Provato su un cortometraggio con *Link* e *Video frames*: clip, durate e tracce video corrette. Altre impostazioni da verificare |
| AAF esportati aperti in Pro Tools e Media Composer | Da verificare |
| macOS | Non ancora disponibile |

La lista completa dei controlli è in [TESTING.md](TESTING.md). Se provi ReaAAF con uno di questi programmi, scrivi com'è andata nelle [Issues](https://github.com/Gimmick-Studio/ReaAAF/issues).

## Per sviluppatori

<details>
<summary>Riga di comando</summary>

Il convertitore funziona anche senza REAPER:

```
reaaaf export progetto.rpp uscita.aaf --media mono --fps 25 --handles 2
reaaaf import file.aaf progetto.rpp
reaaaf import file.aaf - --place-at 10      # stampa l'RPP con l'AAF spostato a 10 s
```

Tutte le opzioni: `reaaaf export -h` e `reaaaf import -h`.
</details>

<details>
<summary>Compilare</summary>

```
cmake -S extension -B build -DREAPER_SDK=<reaper-sdk>/sdk -DWDL_ROOT=<WDL>
cmake --build build --config Release
pip install -r tool/requirements.txt pyinstaller
pyinstaller --onedir --name reaaaf --paths tool --collect-submodules aaf2 tool/reaaaf_main.py
```

Il workflow `build.yml` lo fa da solo a ogni push. Il workflow `screenshots.yml`, da avviare a mano, rifà le immagini di questa pagina.
</details>

## Sostieni il progetto

ReaAAF è gratuito. Se ti fa risparmiare tempo, puoi [offrirmi un caffè su Ko-fi](https://ko-fi.com/U3P12CW9Q2).

## Licenza

[MIT](LICENSE). ReaAAF usa [pyaaf2](https://github.com/markreidvfx/pyaaf2) (MIT), numpy (BSD), REAPER SDK e WDL (Cockos).
