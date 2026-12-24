#!/bin/sh
# Play the boot chime through ALSA once the sound card is ready (max 5s wait).
# Runs early in boot without PipeWire/PulseAudio.
# Prefers cards without HDMI/DP ELD info (i.e. analog outputs), other cards last.
SOUND=/usr/local/share/sounds/boot-chime.wav
[ -f "$SOUND" ] || exit 0

cards_ordered() {
    for c in /sys/class/sound/card[0-9]*; do
        [ -e "$c" ] || continue
        n=${c##*/card}
        ls "$c"/pcm* >/dev/null 2>&1 || continue
        if ls "/proc/asound/card$n"/eld#* >/dev/null 2>&1; then
            echo "B $n"
        else
            echo "A $n"
        fi
    done | sort | awk '{print $2}'
}

deadline=$(( $(date +%s) + 5 ))
while [ "$(date +%s)" -le "$deadline" ]; do
    cards="$(cards_ordered)"
    [ -n "$cards" ] || cards="0"
    for n in $cards; do
        if aplay -q -D "plughw:$n,0" "$SOUND" 2>/dev/null; then
            exit 0
        fi
    done
    sleep 0.1
done
exit 0
