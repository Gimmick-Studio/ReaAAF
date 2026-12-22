# Checklist di prova (REAPER su Windows)

Alcuni comportamenti di REAPER non si possono verificare senza REAPER. Per ognuno dei punti qui sotto annota *OK* oppure cosa succede e, se c'è, il testo della console ReaScript.

## Installazione
1. Dopo il riavvio, nel menu *File* compaiono **Import AAF…** e **Export project as AAF…**, subito sotto *Render…*.
2. In *Actions* cercando "ReaAAF" compaiono le due azioni.

## Import
3. *File › Apri progetto*: il filtro dei file elenca **AAF files** e aprendo un AAF di Resolve il progetto si carica.
4. Trascina un `.aaf` sulla finestra di REAPER: si apre come progetto? Annota cosa succede.
5. **Salvataggio:** dopo un'apertura come nuovo progetto, premi *Salva* (Ctrl+S): REAPER chiede un nome `.rpp` oppure prova a sovrascrivere l'`.aaf`? **Importante.**
6. **Timecode:** la timeline parte dal timecode dell'AAF (es. 01:00:00:00) con la vista in *Timecode*.
7. **Canali:** le clip che usano un solo canale di un WAV polifonico suonano il canale giusto (*Item properties › Take channel mode*: canale N).
8. **Fade e crossfade** sono al posto giusto.
9. **Volume e pan di traccia:** se l'AAF li ha (Resolve li scrive se hai automazioni), controlla in particolare il verso del **pan**: sinistra deve restare sinistra.
10. **File › Import AAF… › Current project, By timecode** con un progetto che parte a 01:00:00:00: le clip cadono nelle stesse posizioni di timecode che hanno in Resolve.

## Export
11. La finestra delle opzioni si apre, ricorda le scelte e Cancel annulla.
12. Esporta un progetto con WAV, un MP3, un video con audio, un item con playrate 1.25 e uno in reverse, con Render attivo: in `<nome> Media/Rendered` (modalità Link) ci sono i WAV renderizzati e suonano come in REAPER.
13. **Playrate:** l'item renderizzato è allineato all'inizio dell'item originale (se è spostato, annota di quanto).
14. Importa l'AAF esportato in **DaVinci Resolve** (*File › Import › Timeline › AAF*) nelle tre modalità Link / Mono / Embed: annota quali vengono accettate, se le clip sono in posizione e se il media è online.
15. Se hai Pro Tools o Media Composer a disposizione (anche in un'altra sala), prova lì la modalità *Mono*.
16. **Automazioni:** una traccia mono con pan tutto a sinistra deve arrivare in Resolve con il pan a sinistra.

## Le novità (pan, fade, mute, fase)
17. **Inviluppo di mute:** una traccia con un inviluppo di mute che la silenzia a metà: nell'AAF quel tratto deve risultare a volume zero e non il contrario (`MUTE_ENV_ONE_IS_UNMUTED` nell'estensione).
18. **Fase:** un item con *Take › Invert phase*, esportato con Render attivo, nell'AAF deve suonare invertito.
19. **Pan di take** su un item mono: in Resolve compare come automazione di pan della traccia per la durata della clip.
20. **Forma dei fade:** in Resolve i fade hanno una curva diversa dalla lineare quando in REAPER lo sono? Annota quali forme arrivano e quali no.
21. **Item mutato:** in Resolve arriva come clip disabilitata.
22. **Traccia mutata o in solo:** in Resolve arriva mutata o in solo.
23. **Cartelle:** una traccia figlia di una cartella con il fader a −6 dB arriva con −6 dB in più.

## Formati per programma
24. Esporta lo stesso progetto con *Stereo = Multichannel clips* e importalo in Resolve: le tracce stereo arrivano come tracce stereo?
25. Con *Mix automation = On clips*: in Resolve il volume di traccia compare come clip gain?
26. Importa in REAPER un AAF di Resolve con clip stereo: deve arrivare un solo item stereo per clip, non due mono.
27. Una traccia con lane fisse (REAPER 7) e più take: nell'AAF c'è solo la lane che suona.

## Video
28. Esporta un progetto con il video di riferimento (MP4 o MOV) e importa l'AAF in Resolve: la traccia video è online e allineata all'audio?
29. Stesso AAF in Pro Tools, se lo hai: il video viene importato con la sessione?
30. Importa in REAPER un AAF di Resolve che contiene il video: compare una traccia video in alto con il file collegato e sincrono?

## Progetti da Premiere
31. Importa l'AAF di Premiere: le tracce video V1–V5 compaiono in alto e il montaggio della camera si vede nella finestra video (se i file MXF/MP4 sono raggiungibili).
32. In *Project Settings › Video* il frame rate è quello della sequenza di Premiere (25 fps), impostato dalla riga `TIMEMODE`. Da verificare anche 23,976 e 29,97 (drop / non drop).
33. I file di un disco esterno (es. «MioDisco») vengono trovati anche se l'AAF li indica come `/MioDisco/...`.

## Video in import
34. *Import AAF… › Ignore the video tracks*: arrivano solo le tracce audio.
35. *Import a video file*: il video scelto va in cima e parte all'inizio della timeline dell'AAF; con *Ignore the audio* l'audio del video non si sente ma l'immagine sì.

## Frame rate
36. Progetto aperto a 30 fps, import di un AAF a 25 con *Current project*: il progetto passa a 25 fps e la console lo dice.
37. Lo stesso con *New project* e con *File › Apri progetto*.

Per ogni problema conserva l'AAF e il testo della console: sono i file che servono per correggere.
