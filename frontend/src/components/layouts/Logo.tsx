import Box from '@mui/material/Box';
import Typography from '@mui/material/Typography';
import AutoAwesomeIcon from '@mui/icons-material/AutoAwesome';
import { BRAND } from '../../theme';

// The JARVIS wordmark from the first UI, with a small blue badge.
export default function Logo({ compact = false }: { compact?: boolean }) {
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, minWidth: 0 }}>
      <Box sx={{
        width: 30, height: 30, borderRadius: '9px', bgcolor: BRAND.blue, color: '#fff', flexShrink: 0,
        display: 'grid', placeItems: 'center', boxShadow: '0 2px 6px rgba(25,118,210,0.35)',
      }}>
        <AutoAwesomeIcon sx={{ fontSize: 18 }} />
      </Box>
      {!compact && (
        <Typography noWrap sx={{
          fontFamily: 'monospace', fontWeight: 700, letterSpacing: '.3rem', fontSize: 18, color: BRAND.blueDark,
        }}>
          JARVIS
        </Typography>
      )}
    </Box>
  );
}
