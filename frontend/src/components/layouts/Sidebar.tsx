import List from '@mui/material/List';
import ListItem from '@mui/material/ListItem';
import ListItemButton from '@mui/material/ListItemButton';
import ListItemText from '@mui/material/ListItemText';
import Box from '@mui/material/Box';
import Typography from '@mui/material/Typography';
import AddIcon from '@mui/icons-material/Add';
import ClearIcon from '@mui/icons-material/Clear';
import IconButton from '@mui/material/IconButton';
import Drawer from '@mui/material/Drawer';
import api from '../../api';


const Sidebar = ({ selectedItem, 
    topics,
    handleActiveFlag,
    reloadTopics,
    mobile = false,
    open = false,
    onClose
 }: any) => {


    const handleNewChat = () => {
        api.post(`/add-new`, )
            .then((res) => {
                handleActiveFlag(res.data.sessionId, res.data.topic);
                reloadTopics();
            })
            .finally(() => {
                console.log("Request completed")
            })
    }

    const clearChat = (sessionId: string) => {
        api.post(`/delete-chat`, { "chat_id": sessionId })
        .then(() => { reloadTopics(); })
    }

    const content = (
            <>
                <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                    <Typography sx={{ color: 'text.primary' }}>CHATS</Typography>
                    <IconButton color="primary" onClick={handleNewChat} aria-label="new chat">
                        <AddIcon />
                    </IconButton>
                </Box>
                <List>
                    {topics?.map((element: any, index: number) => (
                        <ListItem key={index} >
                            <ListItemButton
                                selected={selectedItem === element.sessionId}
                                onClick={() => handleActiveFlag(element.sessionId, element.topic)}>
                                
                                {/* {selectedTopic && index === 0 ? 
                                    <ListItemText primary={selectedTopic} /> :
                                    <> */}
                                        <ListItemText primary={element.topic}
                                            secondary={element.channel === 'telegram' ? 'Telegram' : undefined} />
                                        <IconButton color="primary" 
                                            onClick={(e) => {
                                                e.stopPropagation();
                                                clearChat(element.sessionId);
                                            }}
                                            aria-label="new chat">
                                            <ClearIcon />
                                        </IconButton>
                                    {/* </>
                                } */}
                            </ListItemButton>
                        </ListItem>
                    ))}
                </List>
            </>
    );

    if (mobile) {
        return (
            <Drawer anchor="left" open={open} onClose={onClose}>
                <Box sx={{ width: 'min(80vw, 320px)', boxSizing: 'border-box', p: 2,
                    pt: 'calc(16px + env(safe-area-inset-top))',
                    pb: 'calc(16px + env(safe-area-inset-bottom))',
                    '& .MuiIconButton-root': { p: '10px' } }}>
                    {content}
                </Box>
            </Drawer>
        )
    }

    return(
        <>
            <Box sx={{ width: '20%', 
                flexShrink: 0, 
                borderRight: '1px solid #e0e0e0', 
                minHeight: '100vh', 
                margin: '20px' }}
            >
                {content}
            </Box>
        </>
    )
}

export default Sidebar;