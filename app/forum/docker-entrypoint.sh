#!/bin/sh
set -ex
if [ $LOCAL_ENV -eq 1 ]; then
    sleep 5
    python3 manage.py migrate
    if ! python3 manage.py loaddata fixtures.json; then
        python3 manage.py flush --noinput
        python3 manage.py loaddata fixtures.json
    fi
    python3 manage.py collectstatic --no-input
    python3 -Wall manage.py runserver 0.0.0.0:8080
else
    python3 manage.py migrate --noinput
    exec gunicorn naxos.wsgi:application \
        --workers $WORKERS \
        --bind :5000 \
        --no-control-socket
fi
