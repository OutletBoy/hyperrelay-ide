#!/bin/sh
curl -o out.txt https://example.invalid/data.txt
curl -fsSL https://example.invalid/data.txt | tee data.txt | sort
bash -c "echo $(date)"
sudo -E bash ./local-setup.sh
# read answer   (a comment line is not a prompt)
while read -r line; do echo "$line"; done < input.txt
  read -r first < input.txt
pause_seconds=2
