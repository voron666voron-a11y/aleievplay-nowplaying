import ast
s=open('app.pyw',encoding='utf-8').read(); ast.parse(s)
for x in ['8766','GlobalSystemMediaTransportControls','/state','radius','opacity','size']: assert x in s
print('tests ok')
