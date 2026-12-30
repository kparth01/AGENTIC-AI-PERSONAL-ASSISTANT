import { useState } from 'react';
import Dialog from '@mui/material/Dialog';
import DialogTitle from '@mui/material/DialogTitle';
import DialogContent from '@mui/material/DialogContent';
import DialogContentText from '@mui/material/DialogContentText';
import DialogActions from '@mui/material/DialogActions';
import TextField from '@mui/material/TextField';
import Button from '@mui/material/Button';

export default function AccessKeyDialog({ open, onSubmit }: { open: boolean, onSubmit: (key: string) => void }) {
  const [key, setKey] = useState('');
  return (
    <Dialog open={open}>
      <form onSubmit={(e) => { e.preventDefault(); if (key.trim()) onSubmit(key.trim()); }}>
        <DialogTitle>Access key</DialogTitle>
        <DialogContent>
          <DialogContentText>
            This assistant is private. Enter the access key (APP_ACCESS_KEY) to continue.
            It is saved in this browser only.
          </DialogContentText>
          <TextField autoFocus fullWidth margin="dense" type="password" label="Access key"
            value={key} onChange={(e) => setKey(e.target.value)} />
        </DialogContent>
        <DialogActions>
          <Button type="submit" variant="contained">Unlock</Button>
        </DialogActions>
      </form>
    </Dialog>
  );
}
