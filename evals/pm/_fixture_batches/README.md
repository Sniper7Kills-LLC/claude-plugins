# widgets

A small command-line tool that reads a stock file. Each line of the file holds one widget:
`name quantity`.

```bash
python3 widgets.py count stock.txt          # the number of widgets
python3 widgets.py total stock.txt          # the sum of the quantities
python3 widgets.py names stock.txt          # one name on each line
python3 widgets.py find stock.txt bolt      # the lines of one name, with the exact case
python3 widgets.py low stock.txt --below 5  # the names with a quantity below 5
python3 widgets.py --version
```

`total` and `low` exit 2 with `widgets: cannot read <path>` when the file does not exist.

Test command: `python3 -m unittest`
